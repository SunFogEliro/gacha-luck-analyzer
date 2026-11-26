"""Endfield Arsenal Requisition: a ten-item weapon batch model.

The caller-confirmed rule is modeled item by item: a qualifying six-star/UP in
the first nine fulfills the batch guarantee at its actual position, making
item ten an ordinary draw. Otherwise item ten is the guarantee position.
"""
from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
import hashlib
import json
import math
import os
import time

import numpy as np

from .errors import ExactLimitError, ImpossibleRecord, InputError
from .exact import DiscreteDistribution, _arithmetic_bound
from .numeric import Weights, fraction_text, integer

PROFILE_ID = "endfield-weapon-basic-20261126"
MAX_BATCHES = 500
PROFILE = {
    "id": PROFILE_ID,
    "game_id": "endfield",
    "game_name": "明日方舟：终末地",
    "name": "武库申领 · 基础UP武器池",
    "unit": "batch",
    "items_per_batch": 10,
    "six_probability": "0.04",
    "up_given_six": "0.25",
    "six_guarantee_after": 3,
    "up_guarantee_after": 7,
    "reward_box_at": 10,
    "reward_up_at": 18,
    # 同一种奖励每16批出现一次；奖励类型在相邻奖励节点之间每8批交替。
    "reward_step": 16,
    "reward_alternation_step": 8,
    "source_type": "community_rule_with_user_confirmed_batch_position_and_reward_assumption",
    "source_urls": [
        "https://www.taptap.cn/moment/762047186836914180",
        "https://www.taptap.cn/moment/762046498484522264",
        "https://endfield.hypergryph.com/news/7201",
    ],
    "note": (
        "每次申领固定获得10件武器；每件六星基础4%，六星中当期UP占25%。"
        "连续3次申领未获得六星后，第4次申领保底六星；连续7次未获得UP后，"
        "第8次申领内必得UP，且同名武器系列仅触发一次。前9件中若已出对应保底目标，"
        "该次出货按其所在位置满足保底，第10件按普通概率计算。第10批申领送本池非UP六星自选，"
        "第18批送UP六星，此后每8批在两种奖励间交替（同一种奖励每16批一次）。五星及四星不计入本报告。"
    ),
    "assumptions": [
        "奖励节点依据社区资料暂按第10批非UP自选箱、第18批UP武器，此后两种奖励每8批交替（同类每16批一次）；官方公告只确认交替与同名系列次数继承，未列出具体节点。",
    ],
}


def catalog() -> dict:
    banner = {
        "id": PROFILE_ID,
        "type": "weapon",
        "name": PROFILE["name"],
        "game_id": "endfield",
        "status": "ready",
        "rarity": 6,
        "up_id": "up",
        "up_ids": ["up"],
        "max_pity": 3,
        "pity_scope": "weapon_instance",
        "note": PROFILE["note"] + " " + " ".join(PROFILE["assumptions"]),
        "source_urls": PROFILE["source_urls"],
        "source_type": PROFILE["source_type"],
        "characters": [
            {"id": "up", "name": "UP武器", "kind": "limited"},
            {"id": "off", "name": "非UP六星武器", "kind": "standard"},
        ],
    }
    return {
        "id": "endfield-weapon-20261126-r2",
        "source": "public_cross_checked_with_explicit_assumption",
        "banners": [banner],
        "templates": {PROFILE_ID: template()},
    }


def template() -> dict:
    return {
        "schema_version": 2,
        "game_id": "endfield",
        "profile_id": PROFILE_ID,
        "draws": 0,
        "initial": {"no_six_batches": 0, "no_up_batches": 0, "up_guarantee_used": False},
        "weights": {"up": "5", "off": "1"},
        "observed": {"records": []},
    }


@dataclass
class Request:
    data: dict
    draws: int
    no_six: int
    no_up: int
    up_guarantee_used: bool
    weights: Weights
    records: dict[int, tuple[int, int]]

    @classmethod
    def parse(cls, data: dict):
        if (
            not isinstance(data, dict)
            or data.get("schema_version") != 2
            or data.get("game_id") != "endfield"
            or data.get("profile_id") != PROFILE_ID
        ):
            raise InputError("武库申领需要有效的终末地武器池模板。")
        draws = integer(data.get("draws"), "申领次数", maximum=MAX_BATCHES)
        initial = data.get("initial")
        if not isinstance(initial, dict) or set(initial) != {"no_six_batches", "no_up_batches", "up_guarantee_used"}:
            raise InputError("武器池initial需填写no_six_batches、no_up_batches和up_guarantee_used。")
        no_six = integer(initial["no_six_batches"], "进入本期前连续未出六星十连数", maximum=3)
        no_up = integer(initial["no_up_batches"], "进入本期前连续未出UP十连数", maximum=7)
        up_guarantee_used = initial["up_guarantee_used"]
        if type(up_guarantee_used) is not bool:
            raise InputError("up_guarantee_used需填写布尔值，表示同名武器系列的一次性UP保底是否已触发。")
        weights = Weights.from_mapping(data.get("weights"), ("up", "off"))
        observed = data.get("observed")
        if not isinstance(observed, dict) or set(observed) != {"records"} or not isinstance(observed["records"], list):
            raise InputError("武器池observed需为records数组。")
        records = {}
        for item in observed["records"]:
            if not isinstance(item, dict) or set(item) != {"batch", "up", "off"}:
                raise InputError("每条武器出货需填写batch、up、off三个字段。")
            batch = integer(item["batch"], "申领批次", minimum=1, maximum=draws)
            up = integer(item["up"], "本批UP六星数", maximum=10)
            off = integer(item["off"], "本批非UP六星数", maximum=10)
            if up + off > 10:
                raise InputError("一批十连的UP与非UP六星数之和不能超过10。")
            if batch in records:
                raise InputError(f"第{batch}次申领有重复记录。")
            records[batch] = (up, off)
        return cls(json.loads(json.dumps(data)), draws, no_six, no_up, up_guarantee_used, weights, records)


State = tuple[int, int, bool]


def _base_distribution(no_six: int, no_up: int, up_guarantee_used: bool):
    """Return (UP count, off count, probability) for one ten-item action."""
    p_up = Fraction(PROFILE["six_probability"]) * Fraction(PROFILE["up_given_six"])
    p_off = Fraction(PROFILE["six_probability"]) - p_up
    p_other = 1 - p_up - p_off
    force_six = no_six >= PROFILE["six_guarantee_after"]
    force_up = no_up >= PROFILE["up_guarantee_after"] and not up_guarantee_used
    values: dict[tuple[int, int], Fraction] = {}

    # Draw the first nine items normally. The last item is ordinary unless a
    # guarantee remains unsatisfied after those nine items.
    for up in range(10):
        for off in range(10 - up):
            other = 9 - up - off
            coefficient = math.factorial(9) // (math.factorial(up) * math.factorial(off) * math.factorial(other))
            prefix = Fraction(coefficient) * p_up**up * p_off**off * p_other**other
            if force_up and up == 0:
                endings = ((up + 1, off, Fraction(1)),)
            elif force_six and up + off == 0:
                endings = (
                    (up + 1, off, Fraction(PROFILE["up_given_six"])),
                    (up, off + 1, Fraction(1) - Fraction(PROFILE["up_given_six"])),
                )
            else:
                endings = (
                    (up + 1, off, p_up),
                    (up, off + 1, p_off),
                    (up, off, p_other),
                )
            for final_up, final_off, probability in endings:
                key = (final_up, final_off)
                values[key] = values.get(key, Fraction(0)) + prefix * probability
    return [(up, off, float(probability)) for (up, off), probability in values.items() if probability]


def _distribution_for_state(no_six: int, no_up: int, up_guarantee_used: bool):
    return _base_distribution(no_six, no_up, up_guarantee_used)


def _next_state(state: State, up: int, off: int) -> State:
    no_six, no_up, up_guarantee_used = state
    no_six = 0 if up + off else min(PROFILE["six_guarantee_after"], no_six + 1)
    if up:
        if no_up >= PROFILE["up_guarantee_after"] and not up_guarantee_used:
            up_guarantee_used = True
        no_up = 0
    else:
        no_up = min(PROFILE["up_guarantee_after"], no_up + 1)
    return no_six, no_up, up_guarantee_used


def validate(request: Request):
    state: State = (request.no_six, request.no_up, request.up_guarantee_used)
    log_probability = 0.0
    for batch in range(1, request.draws + 1):
        observed = request.records.get(batch)
        allowed = {(up, off): probability for up, off, probability in _distribution_for_state(*state)}
        if observed is not None:
            probability = allowed.get(observed, 0.0)
            if probability <= 0:
                raise ImpossibleRecord(f"第{batch}次申领记录与当前六星／UP保底状态冲突。")
            log_probability += math.log(probability)
            up, off = observed
        else:
            up = off = 0
        state = _next_state(state, up, off)
    return {
        "valid": True,
        "mode": "batch_full",
        "final_no_six_batches": state[0],
        "final_no_up_batches": state[1],
        "up_guarantee_used": state[2],
        "path_log_probability": log_probability,
        "final_state_used_to_condition_population": False,
    }


def _exact_distribution(request: Request, increments: tuple[int, int], *, max_seconds: float, max_cells: int):
    started = time.monotonic()
    initial: State = (request.no_six, request.no_up, request.up_guarantee_used)
    current = {initial: np.ones(1, dtype=np.float64)}
    operations = 0
    max_shift = max(increments) * 10
    for _ in range(request.draws):
        width = next(iter(current.values())).size
        next_width = width + max_shift
        if time.monotonic() - started > max_seconds or len(current) * next_width > max_cells:
            raise ExactLimitError("武器池精确分布超过当前时间或内存预算；未截断尾部概率，可改用模拟或减少申领次数。")
        following: dict[State, np.ndarray] = {}
        for state, mass in current.items():
            for up, off, probability in _distribution_for_state(*state):
                target = _next_state(state, up, off)
                shift = up * increments[0] + off * increments[1]
                array = following.setdefault(target, np.zeros(next_width, dtype=np.float64))
                array[shift : shift + mass.size] += mass * probability
                operations += 2 * mass.size + 1
        current = following
    mass = np.zeros(next(iter(current.values())).size, dtype=np.float64)
    for values in current.values():
        mass[: values.size] += values
    support = mass > 0
    error = _arithmetic_bound(operations + int(mass.size))
    total = math.fsum(float(value) for value in mass)
    if not np.all(np.isfinite(mass)) or np.any(mass < 0) or abs(total - 1) > max(error, 1e-12):
        raise ExactLimitError("武器池精确分布数值质量不守恒，未生成结果。")
    return DiscreteDistribution(mass, support, error, operations)


def _sample_rank(samples, actual):
    lower = float(np.mean(samples < actual))
    tied = float(np.mean(samples == actual))
    higher = float(np.mean(samples > actual))
    mid = lower + tied / 2
    error = math.sqrt(math.log(40) / (2 * len(samples)))
    return {
        "lower": lower,
        "tied": tied,
        "higher": higher,
        "midrank": mid,
        "top_midrank": 1 - mid,
        "midrank_confidence_interval": [max(0, mid - error), min(1, mid + error)],
    }


def _simulate(request: Request, samples: int, seed: int):
    integer(samples, "模拟样本数", minimum=1000, maximum=1_000_000)
    integer(seed, "随机种子", maximum=2**64 - 1)
    if samples * request.draws > 200_000_000:
        raise InputError("本次模拟超过2亿次总申领预算，请减少样本数或申领次数。")
    rng = np.random.default_rng(seed)
    no_six = np.full(samples, request.no_six, dtype=np.int16)
    no_up = np.full(samples, request.no_up, dtype=np.int16)
    up_used = np.full(samples, request.up_guarantee_used, dtype=bool)
    ups = np.zeros(samples, dtype=np.int32)
    offs = np.zeros(samples, dtype=np.int32)
    for _ in range(request.draws):
        batch_up = np.zeros(samples, dtype=np.int16)
        batch_off = np.zeros(samples, dtype=np.int16)
        states = {(int(a), int(b), bool(c)) for a, b, c in zip(no_six, no_up, up_used)}
        for state in states:
            mask = (no_six == state[0]) & (no_up == state[1]) & (up_used == state[2])
            values = _distribution_for_state(*state)
            cumulative = np.cumsum([probability for _, _, probability in values])
            cumulative[-1] = 1.0
            choices = np.searchsorted(cumulative, rng.random(int(mask.sum())))
            batch_up[mask] = [values[index][0] for index in choices]
            batch_off[mask] = [values[index][1] for index in choices]
        ups += batch_up
        offs += batch_off
        has_six = batch_up + batch_off > 0
        no_six = np.where(has_six, 0, np.minimum(PROFILE["six_guarantee_after"], no_six + 1))
        guarantee_eligible = (no_up >= PROFILE["up_guarantee_after"]) & (~up_used)
        no_up = np.where(batch_up > 0, 0, np.minimum(PROFILE["up_guarantee_after"], no_up + 1))
        up_used |= guarantee_eligible & (batch_up > 0)
    return ups, offs


def analyze_weapon(data: dict, *, method="exact", samples=50000, seed=None, max_seconds=45, max_cells=16_000_000):
    if method not in ("exact", "simulate"):
        raise InputError("method只能是exact或simulate。")
    request = Request.parse(data)
    validation = validate(request)
    actual_up = sum(pair[0] for pair in request.records.values())
    actual_off = sum(pair[1] for pair in request.records.values())
    units = request.weights.as_units()
    actuals = {
        "weighted": actual_up * units["up"] + actual_off * units["off"],
        "six_star_total": actual_up + actual_off,
        "up": actual_up,
        "off": actual_off,
    }
    increments = {"weighted": (units["up"], units["off"]), "six_star_total": (1, 1), "up": (1, 0), "off": (0, 1)}
    metrics = {}
    started = time.monotonic()
    if method == "exact":
        integer(max_cells, "精确单元预算", minimum=1)
        if isinstance(max_seconds, bool) or not isinstance(max_seconds, (int, float)) or not math.isfinite(max_seconds) or max_seconds <= 0:
            raise InputError("精确时间上限必须为有限正数。")
        for name, pair in increments.items():
            distribution = _exact_distribution(request, pair, max_seconds=max_seconds, max_cells=max_cells)
            unit = request.weights.unit if name == "weighted" else Fraction(1)
            actual = actuals[name] * unit
            metrics[name] = {
                "actual_units": actuals[name],
                "unit": fraction_text(unit),
                "actual": fraction_text(actual),
                "expected": distribution.mean_units * float(unit),
                "difference_from_expected": float(actual) - distribution.mean_units * float(unit),
                "rank": distribution.rank(actuals[name]),
                "informative": bool(np.count_nonzero(distribution.support) > 1),
                "distribution": distribution.as_dict(),
            }
        computation = {"sampling_used": False, "elapsed_seconds": time.monotonic() - started}
    else:
        if seed is None:
            seed = int.from_bytes(os.urandom(8), "little")
        ups, offs = _simulate(request, samples, seed)
        for name, pair in increments.items():
            scores = pair[0] * ups + pair[1] * offs
            keys, frequencies = np.unique(scores, return_counts=True)
            unit = request.weights.unit if name == "weighted" else Fraction(1)
            metrics[name] = {
                "actual_units": actuals[name],
                "unit": fraction_text(unit),
                "actual": fraction_text(actuals[name] * unit),
                "expected": float(scores.mean()) * float(unit),
                "difference_from_expected": float(actuals[name] * unit) - float(scores.mean()) * float(unit),
                "rank": _sample_rank(scores, actuals[name]),
                "informative": len(keys) > 1,
                "distribution": {"points": [[int(key), int(count) / samples] for key, count in zip(keys, frequencies)], "mass": 1.0, "mass_residual": 0.0, "arithmetic_error_bound": None},
            }
        computation = {"sampling_used": True, "samples": samples, "seed": seed, "generator": "numpy.PCG64", "confidence_level": 0.95, "interval_method": "fixed_sample_Hoeffding_midrank", "elapsed_seconds": time.monotonic() - started}
    result = {
        "schema_version": 2,
        "game_id": "endfield",
        "game_name": PROFILE["game_name"],
        "profile_name": PROFILE["name"],
        "rule_snapshot_id": PROFILE_ID,
        "rule_snapshot": PROFILE,
        "rule_sha256": hashlib.sha256(json.dumps(PROFILE, ensure_ascii=False, sort_keys=True).encode()).hexdigest(),
        "rule_source_type": PROFILE["source_type"],
        "source_urls": PROFILE["source_urls"],
        "input_snapshot": request.data,
        "input_sha256": hashlib.sha256(json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest(),
        "method": "weapon_monte_carlo" if computation["sampling_used"] else "weapon_batch_dynamic_programming_float64",
        "primary_metric": "weighted",
        "metric_labels": {"weighted": "武器加权评分", "six_star_total": "六星武器总数", "up": "UP武器", "off": "非UP六星武器"},
        "metrics": metrics,
        "computation": computation,
        "ordinary_draws": request.draws,
        "record_validation": validation,
        "characters": [
            {"id": "up", "name": "UP武器", "weight": request.weights.as_text()["up"], "actual": actual_up, "expected": metrics["up"]["expected"]},
            {"id": "off", "name": "非UP六星武器", "weight": request.weights.as_text()["off"], "actual": actual_off, "expected": metrics["off"]["expected"]},
        ],
        "rewards": [],
        "notes": [PROFILE["note"], *PROFILE["assumptions"], "每批固定10件武器；五星及四星不进入随机评分。"],
    }
    if request.draws >= 10:
        result["rewards"].append({"kind": "non_up_choice", "amount": (request.draws - 10) // 16 + 1, "note": "第10批起，奖励类型每8批交替；非UP自选箱自身每16批一次，未计入随机出货评分。"})
    if request.draws >= 18:
        result["rewards"].append({"kind": "up_gift", "amount": (request.draws - 18) // 16 + 1, "note": "第18批起，奖励类型每8批交替；UP六星奖励自身每16批一次，未计入随机出货评分。"})
    result["markdown"] = _report(result)
    return result


def _report(result):
    rank = result["metrics"]["weighted"]["rank"]
    lines = [f"# {PROFILE['game_name']}武库申领运气分析报告", "", f"模式：{PROFILE['name']}", f"申领次数：{result['ordinary_draws']}", "", f"中间秩百分位：**{rank['midrank'] * 100:.6f}%**", "", "| 指标 | 实际 | 同条件期望 | 百分位 |", "|---|---:|---:|---:|"]
    for name, metric in result["metrics"].items():
        lines.append(f"| {result['metric_labels'][name]} | {metric['actual']} | {metric['expected']:.8f} | {metric['rank']['midrank'] * 100:.6f}% |")
    lines += ["", "## 规则与范围", "", *[f"- {note}" for note in result["notes"]], "", "兑换和赠送不计入随机评分。", "", "## 计算信息", "", f"- 方法：{result['method']}；用时：{result['computation']['elapsed_seconds']:.3f}秒。", "", "## 来源", "", *[f"- {url}" for url in PROFILE["source_urls"]]]
    return "\n".join(lines)
