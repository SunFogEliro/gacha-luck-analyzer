from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from fractions import Fraction
from functools import lru_cache
from importlib.resources import files
from pathlib import Path

from .domain import Banner, Event, PoolType, ProbabilityState, SIX_STAR, Source, Transition
from .errors import InputError
from .numeric import decimal_fraction, integer


@dataclass(frozen=True, slots=True)
class Policy:
    pool_type: PoolType
    expedited_milestones: tuple[int, ...]
    expedited_per_milestone: int
    book_milestone: int | None
    book_tickets: int
    token_period: int | None


@dataclass(frozen=True, slots=True)
class RuleSet:
    id: str
    sha256: str
    canonical_json: str
    base: Fraction
    soft_after: int
    increment: Fraction
    hard: int
    up_probability: Fraction
    guarantee: int
    expedited_probability: Fraction
    policies: tuple[Policy, ...]

    @classmethod
    def load(cls, path: Path | str | None = None) -> "RuleSet":
        try:
            text = Path(path).read_text(encoding="utf-8-sig") if path else files("endfield_luck").joinpath(
                "resources/user-confirmed-cn-2026-11-25-r1.json").read_text(encoding="utf-8")
            data = json.loads(text)
        except (OSError, ValueError) as error:
            raise InputError(f"规则文件无法读取：{error}") from error
        return cls.from_dict(data)

    @classmethod
    def from_dict(cls, data: dict) -> "RuleSet":
        try:
            if type(data["schema_version"]) is not int or data["schema_version"] != 1 or data["region"] != "CN":
                raise InputError("仅支持schema_version=1的CN规则快照。")
            if not isinstance(data["snapshot_id"], str) or not data["snapshot_id"]:
                raise InputError("规则快照必须有稳定的snapshot_id。")
            if data["source_type"] not in ("user_confirmed", "official", "wiki_verified"):
                raise InputError("规则快照必须标注支持的来源类型。")
            guarantees = data["first_up_guarantee"]
            expected = {
                "uses_normal_pulls_only": True, "one_time": True,
                "early_normal_up_fulfills": True, "expedited_up_fulfills": False,
                "off_six_star_resets_progress": False,
                "threshold_action": "replace_this_pull_with_current_up",
                "resets_six_star_pity": True, "restarts_after_fulfillment": False,
            }
            if any(guarantees[key] != value for key, value in expected.items()):
                raise InputError("该规则快照的120机制需要新的规则适配器。")
            exp = data["expedited"]
            if any(exp[key] for key in ("soft_pity", "six_star_hard_pity", "changes_normal_pity",
                                         "changes_first_up_guarantee", "changes_reward_progress")):
                raise InputError("该加急机制不受当前适配器支持。")
            if not exp["independent_six_star_trials"]:
                raise InputError("当前适配器要求加急六星独立试验。")
            six = data["common_normal_six_star"]
            if six["models_five_star"] or not six["reset_on_any_six_star"]:
                raise InputError("当前适配器仅支持任意六星重置保底的六星模型。")
            identity = data["single_up_distribution"]
            if identity["off_allocation"] != "equal_per_eligible_character" or not identity["same_on_base_soft_and_80_pity"]:
                raise InputError("当前适配器只支持非UP逐人等分的单UP池。")
            base = decimal_fraction(six["base_probability"], "六星基础概率")
            increment = decimal_fraction(six["soft_pity_increment"], "软保底增幅")
            up = decimal_fraction(identity["up_conditional_probability"], "UP条件概率")
            if up + decimal_fraction(identity["off_conditional_probability"], "非UP条件概率") != 1:
                raise InputError("UP与非UP条件概率和必须为1。")
            hard = integer(six["hard_pity_pull"], "六星硬保底", minimum=2, maximum=80)
            soft = integer(six["soft_pity_after_failures"], "软保底起点", maximum=hard - 1)
            guarantee = integer(guarantees["pull_threshold"], "UP保障抽数", minimum=1)
            expedited = decimal_fraction(exp["six_star_probability_per_pull"], "加急六星概率")
            if not (0 < base <= 1 and 0 < up < 1 and 0 < expedited <= 1):
                raise InputError("基础、UP和加急概率超出有效范围。")
            if base + max(0, hard - 1 - soft) * increment > 1:
                raise InputError("软保底概率超过1。")
            policies = []
            for kind in PoolType:
                raw = data["pool_types"][kind.value]
                expected_scope = {PoolType.CHARTERED: "chartered_all", PoolType.RECONSTRUCTION: "reconstruction_all",
                                  PoolType.STANDARD: "standard_only"}[kind]
                expected_guarantee = {PoolType.CHARTERED: "banner_instance", PoolType.RECONSTRUCTION: "character_rerun_family",
                                      PoolType.STANDARD: None}[kind]
                if (raw["six_star_pity_scope"] != expected_scope or raw["up_guarantee_scope"] != expected_guarantee
                        or raw["reward_scope"] != expected_guarantee):
                    raise InputError("该继承规则需要新的规则适配器。")
                if kind != PoolType.STANDARD:
                    roster = "eligible_prior_two_limited_and_standard" if kind == PoolType.CHARTERED else "standard_only"
                    carry = "this_instance_only" if kind == PoolType.CHARTERED else "same_rerun_family"
                    if raw["off_roster"] != roster or raw["expedited_carry"] != carry or raw["token_is_random_pull"]:
                        raise InputError("该卡池名单或奖励语义需要新的规则适配器。")
                milestones = tuple(raw.get("expedited_normal_milestones", []))
                for point in milestones:
                    integer(point, "加急奖励阈值", minimum=1)
                if tuple(sorted(set(milestones))) != milestones:
                    raise InputError("奖励阈值必须递增且不重复。")
                book = raw.get("intelligence_book_milestone")
                period = raw.get("token_period")
                if book is not None:
                    integer(book, "情报书阈值", minimum=1)
                if period is not None:
                    integer(period, "信物奖励周期", minimum=1)
                if kind != PoolType.CHARTERED and book is not None:
                    raise InputError("只有特许支持下一期情报书。")
                policies.append(Policy(kind, milestones,
                    integer(raw.get("expedited_pulls_per_milestone", 0), "每次加急奖励数量"),
                    book, integer(raw.get("book_normal_tickets", 0), "情报书凭证数"), period))
            canonical = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            return cls(data["snapshot_id"], hashlib.sha256(canonical.encode()).hexdigest(), canonical,
                       base, soft, increment, hard, up, guarantee, expedited, tuple(policies))
        except (KeyError, TypeError, AttributeError) as error:
            raise InputError(f"规则快照缺少或包含无效字段：{error}") from error

    def policy(self, kind: PoolType) -> Policy:
        return next(policy for policy in self.policies if policy.pool_type == kind)

    def hazard(self, pity: int) -> Fraction:
        integer(pity, "六星垫抽", maximum=self.hard - 1)
        k = pity + 1
        return Fraction(1) if k == self.hard else self.base + max(0, k - self.soft_after) * self.increment


@lru_cache(maxsize=65536)
def transitions(rules: RuleSet, banner: Banner, source: Source, pity: int, fulfilled: bool,
                normal_count: int) -> tuple[Transition, ...]:
    if source == Source.NORMAL and banner.up_id and not fulfilled and normal_count + 1 == rules.guarantee:
        return (Transition(Fraction(1), banner.up_id, True, 0, True, "first_up_120"),)
    if banner.up_id and source == Source.NORMAL and not fulfilled and normal_count >= rules.guarantee:
        raise InputError("未完成UP保障的普通累计已超过保障阈值。")
    chance = rules.expedited_probability if source == Source.EXPEDITED else rules.hazard(pity)
    next_failure_pity = pity if source == Source.EXPEDITED else pity + 1
    result = []
    if chance < 1:
        result.append(Transition(1 - chance, None, False, next_failure_pity, fulfilled, "none"))
    trigger = "six_star_pity" if source == Source.NORMAL and pity + 1 == rules.hard else "none"
    if not banner.up_id:
        result.append(Transition(chance, SIX_STAR, False, 0, fulfilled, trigger))
    else:
        off_count = len(banner.characters) - 1
        for character in banner.characters:
            is_up = character.id == banner.up_id
            identity = rules.up_probability if is_up else (1 - rules.up_probability) / off_count
            result.append(Transition(chance * identity, character.id, is_up,
                pity if source == Source.EXPEDITED else 0,
                fulfilled or (is_up and source == Source.NORMAL), trigger))
    return tuple(result)


def event_transitions(rules: RuleSet, event: Event, state: ProbabilityState) -> tuple[Transition, ...]:
    fulfilled = state.fulfilled[event.guarantee_index] if event.guarantee_index is not None else True
    return transitions(rules, event.banner, event.source, state.pity[event.pity_index], fulfilled,
                       event.normal_count_before)


def apply_transition(state: ProbabilityState, event: Event, transition: Transition) -> ProbabilityState:
    pity = list(state.pity)
    pity[event.pity_index] = transition.next_pity
    fulfilled = list(state.fulfilled)
    if event.guarantee_index is not None:
        fulfilled[event.guarantee_index] = transition.fulfilled
    return ProbabilityState(tuple(pity), tuple(fulfilled))
