from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Mapping

from .domain import Banner, Character, PoolType, ScopeInitial, Segment, SIX_STAR, Source
from .errors import InputError
from .numeric import Weights, boolean, integer
from .rules import RuleSet


def _object(value, name: str) -> Mapping:
    if not isinstance(value, Mapping) or any(not isinstance(key, str) for key in value):
        raise InputError(f"{name}必须是JSON对象。")
    return value


def _required(value: Mapping, key: str, name: str):
    if key not in value:
        raise InputError(f"缺少{name}.{key}，不能自行假设初始条件或出货结果。")
    return value[key]


def _text(value, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise InputError(f"{name}必须为非空字符串。")
    return value


def _array(value, name: str) -> list:
    if not isinstance(value, list):
        raise InputError(f"{name}必须为数组。")
    return value


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise InputError(f"JSON重复字段：{key}。")
        result[key] = value
    return result


def read_json(path: Path | str) -> dict:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8-sig"), parse_float=Decimal,
                          parse_constant=lambda value: (_ for _ in ()).throw(InputError(f"不允许{value}。")),
                          object_pairs_hook=_unique_object)
    except (OSError, ValueError) as error:
        if isinstance(error, InputError):
            raise
        raise InputError(f"无法读取输入JSON：{error}") from error


@dataclass(frozen=True, slots=True)
class SixStarRecord:
    pull: int
    character_id: str
    trigger: str | None
    is_up: bool | None


@dataclass(frozen=True, slots=True)
class ObservedSegment:
    counts: tuple[tuple[str, int], ...]
    records: tuple[SixStarRecord, ...]


@dataclass(frozen=True, slots=True)
class AnalysisRequest:
    banners: tuple[Banner, ...]
    plan: tuple[Segment, ...]
    pity: tuple[tuple[PoolType, int], ...]
    scopes: tuple[tuple[str, ScopeInitial], ...]
    tickets: tuple[tuple[str, int], ...]
    weights: Weights
    observation_mode: str
    observations: tuple[ObservedSegment, ...]
    final_pity: tuple[tuple[PoolType, int], ...]
    final_pending: tuple[tuple[str, bool], ...]
    canonical_json: str
    sha256: str

    def banner(self, key: str) -> Banner:
        return next(banner for banner in self.banners if banner.id == key)

    @property
    def is_standard(self) -> bool:
        return all(self.banner(segment.banner_id).pool_type == PoolType.STANDARD for segment in self.plan)

    @classmethod
    def load(cls, path: Path | str, rules: RuleSet) -> "AnalysisRequest":
        return cls.from_dict(read_json(path), rules)

    @classmethod
    def from_dict(cls, data: dict, rules: RuleSet) -> "AnalysisRequest":
        data = _object(data, "input")
        if type(_required(data, "schema_version", "input")) is not int or data["schema_version"] != 1:
            raise InputError("输入仅支持schema_version=1。")
        if _required(data, "rule_snapshot_id", "input") != rules.id:
            raise InputError("输入指定的规则快照与当前载入快照不同。")
        banners = []
        for item in _array(_required(data, "banners", "input"), "banners"):
            raw = _object(item, "banner")
            try:
                kind = PoolType(_required(raw, "type", "banner"))
            except ValueError as error:
                raise InputError("仅支持chartered、reconstruction、standard；庆典池需要独立规则。") from error
            key = _text(_required(raw, "id", "banner"), "banner.id")
            up = raw.get("up_id")
            characters = []
            for item_char in _array(raw.get("characters", []), f"{key}.characters"):
                char = _object(item_char, "character")
                category = _required(char, "kind", "character")
                if category not in ("limited", "standard"):
                    raise InputError("角色kind只能是limited或standard。")
                character_id = _text(_required(char, "id", "character"), "character.id")
                if character_id == SIX_STAR:
                    raise InputError(f"{SIX_STAR}是基础总数的保留ID。")
                characters.append(Character(character_id, _text(char.get("name", character_id), "character.name"), category))
            ids = [char.id for char in characters]
            if len(ids) != len(set(ids)):
                raise InputError(f"卡池{key}有重复角色。")
            if kind == PoolType.STANDARD:
                if up is not None or characters:
                    raise InputError("基础模式只分析六星总数，up_id应为null、characters应为空。")
            elif not isinstance(up, str) or up not in ids or len(ids) < 2:
                raise InputError(f"卡池{key}必须含唯一UP及至少一名非UP。")
            if kind == PoolType.RECONSTRUCTION and any(char.id != up and char.kind != "standard" for char in characters):
                raise InputError("重构池非UP只能包含常驻角色。")
            family = raw.get("family_id")
            if kind == PoolType.RECONSTRUCTION:
                family = _text(family, "重构family_id")
            elif family is not None:
                raise InputError("只有重构池使用family_id。")
            next_id = raw.get("next_banner_id")
            if next_id is not None:
                _text(next_id, "next_banner_id")
                if kind != PoolType.CHARTERED or next_id == key:
                    raise InputError("next_banner_id只能指向下一期特许，不能指向自己。")
            urls = tuple(_text(url, "source_urls") for url in _array(raw.get("source_urls", []), "source_urls"))
            banners.append(Banner(key, _text(_required(raw, "name", "banner"), "banner.name"), kind,
                _text(_required(raw, "version", "banner"), "banner.version"), tuple(characters), up, family,
                next_id, urls, boolean(raw.get("is_demo", False), "is_demo")))
        by_id = {banner.id: banner for banner in banners}
        if not banners or len(by_id) != len(banners):
            raise InputError("必须提供卡池，且卡池ID不可重复。")
        family_up = {}
        character_metadata = {}
        for banner in banners:
            if banner.family_id:
                previous = family_up.setdefault(banner.family_id, banner.up_id)
                if previous != banner.up_id:
                    raise InputError("同一重构family_id不能指向不同UP角色。")
            if banner.next_banner_id in by_id and by_id[banner.next_banner_id].pool_type != PoolType.CHARTERED:
                raise InputError("下一期情报书目标必须是特许池。")
            for character in banner.characters:
                if character.id in character_metadata and character_metadata[character.id].kind != character.kind:
                    raise InputError(f"角色{character.id}在不同卡池中的限定/常驻类别不一致。")
                character_metadata[character.id] = character

        segments = []
        for item in _array(_required(data, "plan", "input"), "plan"):
            raw = _object(item, "plan segment")
            banner_id = _text(_required(raw, "banner_id", "plan"), "plan.banner_id")
            if banner_id not in by_id:
                raise InputError(f"计划包含未定义卡池：{banner_id}。")
            try:
                source = Source(_required(raw, "source", "plan"))
            except ValueError as error:
                raise InputError("抽取来源只能是normal或expedited。") from error
            count = integer(_required(raw, "count", "plan"), "抽数", maximum=10000)
            funding = raw.get("funding", "external")
            if funding not in ("external", "book_ticket") or (source == Source.EXPEDITED and funding != "external"):
                raise InputError("funding仅可为external或普通抽取的book_ticket。")
            if by_id[banner_id].pool_type == PoolType.STANDARD and source == Source.EXPEDITED:
                raise InputError("基础寻访没有加急抽取。")
            segments.append(Segment(banner_id, source, count, funding))
        if not segments or sum(segment.count for segment in segments) > 10000:
            raise InputError("计划需至少一个段落，总抽数最多10000；精确计算还受资源预算限制。")
        used_banners = {segment.banner_id for segment in segments}
        used_types = {by_id[key].pool_type for key in used_banners}
        if PoolType.STANDARD in used_types and len(used_types) != 1:
            raise InputError("基础六星总数分析应单独提交，不能与角色权重分析混合。")
        used_ids = tuple(sorted({char_id for key in used_banners for char_id in by_id[key].eligible_ids}))
        if used_types == {PoolType.STANDARD}:
            if "weights" in data:
                raise InputError("基础分析不设置逐角色权重，自动使用六星总数。")
            weights = Weights.from_mapping({SIX_STAR: 1}, (SIX_STAR,))
        else:
            weights = Weights.from_mapping(_required(data, "weights", "input"), used_ids)

        initial = _object(_required(data, "initial", "input"), "initial")
        raw_pity = _object(_required(initial, "pity", "initial"), "initial.pity")
        pity = []
        for kind in used_types:
            pity.append((kind, integer(_required(raw_pity, kind.value, "initial.pity"), "初始六星垫抽", maximum=rules.hard - 1)))
        if set(raw_pity) - {kind.value for kind in PoolType}:
            raise InputError("initial.pity含未知卡池类型。")
        raw_scopes = _object(_required(initial, "scopes", "initial"), "initial.scopes")
        scope_types = {banner.scope: banner.pool_type for banner in banners}
        if set(raw_scopes) - set(scope_types):
            raise InputError("初始状态包含没有对应卡池的作用域。")
        for key in used_banners:
            _required(raw_scopes, by_id[key].scope, "initial.scopes")
        scopes = []
        for key, raw in raw_scopes.items():
            raw = _object(raw, key)
            kind = scope_types[key]
            total = integer(_required(raw, "normal_count", key), "初始普通累计")
            if kind == PoolType.STANDARD:
                pending = None
                if raw.get("guarantee_pending") is not None:
                    raise InputError("基础寻访没有UP保障状态。")
            else:
                pending = boolean(_required(raw, "guarantee_pending", key), "初始120保障状态")
                if pending and total >= rules.guarantee:
                    raise InputError("pending状态下普通累计必须小于120保障阈值。")
                if not pending and total == 0:
                    raise InputError("普通累计0时，不能已经通过普通UP完成120保障。")
            available = integer(_required(raw, "expedited_remaining", key), "初始可用加急次数")
            policy = rules.policy(kind)
            earned = sum(total >= point for point in policy.expedited_milestones) * policy.expedited_per_milestone
            if available > earned:
                raise InputError("初始加急余额超过该作用域已经获得的奖励次数。")
            book = boolean(_required(raw, "book_pending", key), "初始待转换情报书")
            if book and (policy.book_milestone is None or total < policy.book_milestone):
                raise InputError("该作用域尚未获得情报书。")
            scopes.append((key, ScopeInitial(total, pending, available, book)))
        tickets = _object(_required(initial, "tickets", "initial"), "initial.tickets")
        for key, value in tickets.items():
            if key not in by_id or by_id[key].pool_type != PoolType.CHARTERED:
                raise InputError("专有凭证必须指定一个已定义的特许池。")
            integer(value, "初始专有凭证")

        observation = _object(_required(data, "observed", "input"), "observed")
        mode = _required(observation, "mode", "observed")
        if mode not in ("counts", "full"):
            raise InputError("observed.mode只能为counts或full。")
        actual_segments = _array(_required(observation, "segments", "observed"), "observed.segments")
        if len(actual_segments) != len(segments):
            raise InputError("出货记录段数必须与计划完全一致。")
        observations = []
        for index, (segment, item) in enumerate(zip(segments, actual_segments)):
            raw = _object(item, f"出货段{index + 1}")
            eligible = by_id[segment.banner_id].eligible_ids
            counts = {}
            records = []
            if mode == "counts":
                values = _object(_required(raw, "counts", "出货段"), "counts")
                for key, value in values.items():
                    if key not in eligible:
                        raise InputError(f"角色{key}不属于第{index + 1}段的卡池名单。")
                    counts[key] = integer(value, f"{key}出货数", maximum=segment.count)
            else:
                for record in _array(_required(raw, "six_stars", "出货段"), "six_stars"):
                    record = _object(record, "six_star")
                    position = integer(_required(record, "pull", "six_star"), "出货抽数", minimum=1, maximum=segment.count)
                    key = _text(_required(record, "character_id", "six_star"), "six_star.character_id")
                    if key not in eligible:
                        raise InputError(f"角色{key}不属于第{index + 1}段的卡池名单。")
                    trigger = record.get("trigger")
                    if trigger is not None and trigger not in ("none", "six_star_pity", "first_up_120"):
                        raise InputError("未知的保底标志。")
                    is_up = record.get("is_up")
                    if is_up is not None:
                        boolean(is_up, "记录is_up")
                    records.append(SixStarRecord(position, key, trigger, is_up))
                    counts[key] = counts.get(key, 0) + 1
                if [record.pull for record in records] != sorted({record.pull for record in records}):
                    raise InputError("六星出货点必须递增且同一抽不可重复。")
            if sum(counts.values()) > segment.count:
                raise InputError("六星总数超过该段实际抽数。")
            observations.append(ObservedSegment(tuple(sorted(counts.items())), tuple(records)))
        final = _object(observation.get("final_state", {}), "final_state")
        final_pity = []
        for key, value in _object(final.get("pity", {}), "final_state.pity").items():
            try:
                kind = PoolType(key)
            except ValueError as error:
                raise InputError("最终垫抽包含未知类型。") from error
            if kind not in used_types:
                raise InputError("不能用未参与本次抽取的类型筛选最终状态。")
            final_pity.append((kind, integer(value, "最终垫抽", maximum=rules.hard - 1)))
        final_pending = []
        used_scopes = {by_id[key].scope for key in used_banners}
        for key, value in _object(final.get("guarantee_pending", {}), "final_state.guarantee_pending").items():
            if key not in used_scopes or scope_types[key] == PoolType.STANDARD:
                raise InputError("最终保障包含未参与的作用域或基础池。")
            final_pending.append((key, boolean(value, "最终保障状态")))
        canonical = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                               default=lambda value: str(value) if isinstance(value, Decimal) else value)
        return cls(tuple(banners), tuple(segments), tuple(sorted(pity)), tuple(sorted(scopes)),
                   tuple(sorted(tickets.items())), weights, mode, tuple(observations), tuple(final_pity),
                   tuple(final_pending), canonical, hashlib.sha256(canonical.encode()).hexdigest())
