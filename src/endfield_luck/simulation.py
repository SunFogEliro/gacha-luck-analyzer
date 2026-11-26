from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass
import json
import math
import platform
import secrets
import time

import numpy as np

from . import __version__
from .domain import Source
from .errors import AnalysisCancelled, InputError
from .input import AnalysisRequest
from .numeric import fraction_text
from .plan import compile_plan
from .rules import RuleSet
from .validation import state_as_dict, validate_observation


@dataclass(frozen=True, slots=True)
class SimulationOptions:
    seconds: float = 5.0
    seed: int | None = None
    samples: int | None = None
    replay_batches: tuple[int, ...] | None = None
    max_batch: int = 32768
    alpha: float = 0.05

    def __post_init__(self):
        if isinstance(self.seconds, bool) or not isinstance(self.seconds, (int, float)) or not math.isfinite(self.seconds) or not 0 < self.seconds <= 86400:
            raise InputError("模拟时间必须在0至86400秒之间。")
        if self.seed is not None and (type(self.seed) is not int or not 0 <= self.seed < 2**63):
            raise InputError("随机种子必须为0至2^63−1的整数。")
        if self.samples is not None and (type(self.samples) is not int or not 1 <= self.samples <= 100_000_000):
            raise InputError("复现样本数必须为1至一亿的整数。")
        if type(self.max_batch) is not int or not 1 <= self.max_batch <= 1_000_000:
            raise InputError("批大小超出范围。")
        if isinstance(self.alpha, bool) or not isinstance(self.alpha, (int, float)) or not 0 < self.alpha < 1:
            raise InputError("alpha必须在0至1之间。")
        if self.replay_batches is not None:
            if (self.samples is None or self.seed is None or not isinstance(self.replay_batches, (tuple, list))
                    or not self.replay_batches
                    or any(type(n) is not int or not 1 <= n <= self.max_batch for n in self.replay_batches)):
                raise InputError("重放需要种子、样本数与批计划，每批不得超过max_batch。")
            if sum(self.replay_batches) != self.samples:
                raise InputError("重放批计划之和与样本数不符。")


def _interval(estimate: float, count: int, alpha: float) -> tuple[list[float], float]:
    # alpha_n = 6 alpha / (pi^2 n^2), summed over all integer n.
    log_alpha_n = math.log(6 * alpha / math.pi**2) - 2 * math.log(count)
    radius = math.sqrt((math.log(2) - log_alpha_n) / (2 * count))
    return [max(0.0, estimate - radius), min(1.0, estimate + radius)], log_alpha_n


def empirical_metric(histogram: Counter, actual: int, count: int, alpha: float) -> dict:
    lower = sum(value for score, value in histogram.items() if score < actual)
    tied = histogram.get(actual, 0)
    higher = count - lower - tied
    mid = (lower + .5 * tied) / count
    interval, log_alpha_n = _interval(mid, count, alpha)
    higher_interval, _ = _interval(higher / count, count, alpha)
    if higher == 0:
        # One-sided exact zero-event bound with the same alpha_n spending.
        higher_interval[1] = -math.expm1(log_alpha_n / count)
    return {
        "lower": lower / count, "tied": tied / count, "higher": higher / count,
        "midrank": mid, "top_midrank": 1 - mid,
        "midrank_confidence_interval": interval, "higher_confidence_interval": higher_interval,
        "confidence_method": "hoeffding_union_over_n_alpha_spending",
        "lower_structurally_zero": False, "higher_structurally_zero": False,
        "zero_higher_upper_bound": higher_interval[1] if higher == 0 else None,
        "raw_counts": {"lower": lower, "tied": tied, "higher": higher},
    }


def simulate(request: AnalysisRequest, rules: RuleSet, *, options: SimulationOptions | None = None,
             progress=None, cancelled=None, clock=time.perf_counter) -> dict:
    options = options or SimulationOptions()
    plan = compile_plan(request, rules)
    validation = validate_observation(request, rules, plan, check=lambda: (
        (_ for _ in ()).throw(AnalysisCancelled("模拟准备期间已停止。")) if cancelled and cancelled() else None))
    ids = request.weights.ids
    weights_map = request.weights.as_units()
    max_score = max(weights_map.values()) * len(plan.events)
    if max_score > np.iinfo(np.int64).max:
        raise InputError("当前小数精度超出模拟整数评分范围；可共同缩放权重或使用精确算法。")
    seed = options.seed if options.seed is not None else secrets.randbits(63)
    rng = np.random.Generator(np.random.PCG64(seed))
    index_by_id = {key: index for index, key in enumerate(ids)}
    weight_vector = np.array([weights_map[key] for key in ids], dtype=np.int64)
    hazard = np.array([float(rules.hazard(pity)) for pity in range(rules.hard)])
    actual_by_source = {source.value: dict.fromkeys(ids, 0) for source in Source}
    actual_up = 0
    actual_six = 0
    for segment, observation in zip(request.plan, request.observations):
        banner = request.banner(segment.banner_id)
        for key, value in observation.counts:
            actual_by_source[segment.source.value][key] += value
            actual_up += value if key == banner.up_id else 0
            actual_six += value
    actuals = {"weighted": sum(weights_map[key] * sum(actual_by_source[source.value][key] for source in Source) for key in ids),
               "six_star_total": actual_six, "up": actual_up, "off": actual_six - actual_up}
    metric_names = ("six_star_total",) if request.is_standard else ("weighted", "six_star_total", "up", "off")
    histograms = {name: Counter() for name in metric_names}
    source_totals = np.zeros((2, len(ids)), dtype=np.int64)
    first_up_histogram = Counter()
    first_unhit = 0
    completed = 0
    batch_plan = []
    batch_size = min(options.max_batch, 1 if len(plan.events) >= 2000 else 32)
    # Budget begins before allocation of the first warmup batch, after record validation.
    started = clock()
    last_progress = started
    reason = "sample_count" if options.samples is not None else "time_limit"
    discarded = 0
    while True:
        now = clock()
        if cancelled and cancelled():
            reason = "user_stopped"
            break
        if options.samples is None and now - started >= options.seconds:
            break
        if options.samples is not None and completed >= options.samples:
            break
        if options.replay_batches is not None:
            batch_size = options.replay_batches[len(batch_plan)]
        elif options.samples is not None:
            batch_size = min(batch_size, options.samples - completed)
        batch_started = clock()
        pities = np.repeat(np.array(plan.initial_state.pity, dtype=np.int16)[:, None], batch_size, axis=1)
        fulfilled = np.repeat(np.array(plan.initial_state.fulfilled, dtype=np.bool_)[:, None], batch_size, axis=1)
        counts = np.zeros((2, len(ids), batch_size), dtype=np.int32)
        total = np.zeros(batch_size, dtype=np.int32)
        up = np.zeros(batch_size, dtype=np.int32)
        score = np.zeros(batch_size, dtype=np.int64)
        first = np.full(batch_size, -1, dtype=np.int32)
        aborted = False
        for event_number, event in enumerate(plan.events):
            if event_number % 16 == 0:
                if cancelled and cancelled():
                    reason, aborted = "user_stopped", True
                    break
                if options.samples is None and clock() - started >= options.seconds:
                    aborted = True
                    break
            normal = event.source == Source.NORMAL
            pity = pities[event.pity_index]
            chance = hazard[pity] if normal else float(rules.expedited_probability)
            hit = rng.random(batch_size) < chance
            force = np.zeros(batch_size, dtype=np.bool_)
            if normal and event.guarantee_index is not None and event.normal_count_before + 1 == rules.guarantee:
                force = ~fulfilled[event.guarantee_index]
                hit |= force
            players = np.flatnonzero(hit)
            if normal:
                pity += 1
                pity[hit] = 0
            if not players.size:
                continue
            if event.banner.up_id:
                hit_up = (rng.random(players.size) < float(rules.up_probability)) | force[players]
                character_indices = np.full(players.size, index_by_id[event.banner.up_id], dtype=np.intp)
                off_players = np.flatnonzero(~hit_up)
                off_ids = [index_by_id[character.id] for character in event.banner.characters if character.id != event.banner.up_id]
                if off_players.size:
                    choice = rng.integers(0, len(off_ids), size=off_players.size)
                    character_indices[off_players] = np.array(off_ids)[choice]
                if normal:
                    fulfilled[event.guarantee_index, players[hit_up]] = True
                    not_seen = first[players[hit_up]] == -1
                    first[players[hit_up][not_seen]] = event.ordinary_index
                up[players[hit_up]] += 1
            else:
                character_indices = np.full(players.size, 0, dtype=np.intp)
            source_index = 0 if normal else 1
            counts[source_index, character_indices, players] += 1
            total[players] += 1
            score[players] += weight_vector[character_indices]
        if aborted:
            discarded += batch_size
            break
        vectors = {"weighted": score, "six_star_total": total, "up": up, "off": total - up}
        for name in metric_names:
            values, frequencies = np.unique(vectors[name], return_counts=True)
            histograms[name].update({int(value): int(frequency) for value, frequency in zip(values, frequencies)})
        source_totals += counts.sum(axis=2, dtype=np.int64)
        values, frequencies = np.unique(first[first >= 0], return_counts=True)
        first_up_histogram.update({int(value): int(frequency) for value, frequency in zip(values, frequencies)})
        first_unhit += int(np.count_nonzero(first < 0))
        completed += batch_size
        batch_plan.append(batch_size)
        now = clock()
        if progress and (now - last_progress >= .2 or options.samples is not None and completed == options.samples):
            primary = "six_star_total" if request.is_standard else "weighted"
            estimate = empirical_metric(histograms[primary], actuals[primary], completed, options.alpha / (4 * len(metric_names)))
            progress({"completed": completed, "players_per_second": completed / max(now - started, 1e-9),
                      "elapsed_seconds": now - started,
                      "remaining_seconds": max(0.0, options.seconds - (now - started)) if options.samples is None else None,
                      "midrank": estimate["midrank"], "confidence_interval": estimate["midrank_confidence_interval"]})
            last_progress = now
        if options.replay_batches is None:
            batch_time = max(now - batch_started, 1e-6)
            remaining_time = options.seconds - (now - started)
            target = min(.08, max(.001, remaining_time / 2)) if options.samples is None else .08
            batch_size = max(1, min(options.max_batch, batch_size * 4, int(batch_size * target / batch_time)))
    if completed == 0:
        raise AnalysisCancelled("预算或停止前没有完成任何完整虚拟玩家；请增加时间后计算。")
    elapsed = clock() - started
    metrics = {}
    for name in metric_names:
        histogram = histograms[name]
        unit = request.weights.unit if name == "weighted" else 1
        actual = actuals[name] * unit
        expected = sum(key * value for key, value in histogram.items()) / completed * float(unit)
        rank = empirical_metric(histogram, actuals[name], completed, options.alpha / (4 * len(metric_names)))
        metrics[name] = {"actual_units": actuals[name], "actual": fraction_text(actual) if name == "weighted" else str(actual),
            "unit": fraction_text(unit) if name == "weighted" else "1", "expected": expected,
            "difference_from_expected": float(actual) - expected, "rank": rank,
            "informative": True, "display_band": "模拟估计，分档以误差范围为准",
            "distribution": {"mass": 1.0, "mass_residual": 0.0, "arithmetic_error_bound": 0.0,
                "statistical_confidence_interval": rank["midrank_confidence_interval"],
                "points": [[key, value / completed] for key, value in sorted(histogram.items())],
                "observed_scores": len(histogram)}}
    names = {character.id: character.name for banner in request.banners for character in banner.characters}
    characters = []
    for index, key in enumerate(ids):
        actual = sum(actual_by_source[source.value][key] for source in Source)
        expected = float(source_totals[:, index].sum()) / completed
        characters.append({"id": key, "name": names.get(key, "六星总数"), "weight": request.weights.as_text()[key],
            "actual": actual, "actual_by_source": {source.value: actual_by_source[source.value][key] for source in Source},
            "expected": expected, "expected_by_source": {"normal": float(source_totals[0, index]) / completed,
                "expedited": float(source_totals[1, index]) / completed}, "difference_from_expected": actual - expected})
    ordinary = sum(segment.count for segment in request.plan if segment.source == Source.NORMAL)
    restricted = (sum(key * value for key, value in first_up_histogram.items()) + first_unhit * ordinary) / completed
    first_result = {"metric": "first_normal_up_sample_estimate", "normal_horizon": ordinary,
        "right_censored_probability": first_unhit / completed, "certain_within_plan": False,
        "expected_normal_draws": None, "restricted_mean_normal_draws": restricted,
        "conditional_mean_if_hit": sum(key * value for key, value in first_up_histogram.items()) / (completed - first_unhit)
            if completed != first_unhit else None,
        "pmf": [{"normal_draw": key, "probability": value / completed} for key, value in sorted(first_up_histogram.items())]}
    return {
        "schema_version": 1, "engine_version": __version__, "method": "timed_monte_carlo_numpy_pcg64",
        "rule_snapshot_id": rules.id, "rule_sha256": rules.sha256, "rule_source_type": json.loads(rules.canonical_json)["source_type"],
        "input_sha256": request.sha256, "rule_snapshot": json.loads(rules.canonical_json),
        "input_snapshot": json.loads(request.canonical_json), "runtime": {"python": platform.python_version(), "numpy": np.__version__},
        "primary_metric": "six_star_total" if request.is_standard else "weighted", "metrics": metrics,
        "characters": characters, "ordinary_draws": ordinary,
        "expedited_draws": sum(segment.count for segment in request.plan if segment.source == Source.EXPEDITED),
        "record_validation": {"valid": True, "mode": validation.mode, "possible_final_states": len(validation.final_states),
            "final_state": state_as_dict(validation.final_states[0], plan, request) if len(validation.final_states) == 1 else None,
            "path_log_probability": validation.path_log_probability, "final_state_used_to_condition_population": False},
        "rewards": [asdict(reward) for reward in plan.rewards], "final_resources": plan.final_resources,
        "normal_first_up": None if request.is_standard else first_result,
        "computation": {"sampling_used": True, "elapsed_seconds": elapsed, "samples": completed, "seed": seed,
            "generator": "PCG64", "stop_reason": reason, "batch_sizes": batch_plan,
            "max_batch": options.max_batch, "alpha": options.alpha,
            "discarded_partial_players": discarded, "budget_seconds": options.seconds,
            "confidence_level_simultaneous": 1 - options.alpha,
            "confidence_method": "anytime_hoeffding_alpha_spending_with_exact_zero_event_upper_bound",
            "reproduction": "同一种子、相同输入和batch_sizes，在相同NumPy版本下重放；单独同种子同秒数不保证N一致。"},
        "scope": {"six_star_only": True, "deterministic_rewards_in_random_score": False,
            "demo_catalog": any(request.banner(segment.banner_id).is_demo for segment in request.plan)},
    }
