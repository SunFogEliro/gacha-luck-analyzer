from __future__ import annotations

import json
import platform
import time
from dataclasses import asdict

import numpy as np

from . import __version__
from .domain import Source
from .exact import Budget, ExactOptions, build_graph, first_normal_up, score_distribution
from .input import AnalysisRequest
from .numeric import fraction_text
from .plan import compile_plan
from .rules import RuleSet
from .validation import state_as_dict, validate_observation


def _classification(percentile: float) -> str:
    for threshold, label in [(0.1, "非酋区间"), (0.5, "普通偏低"), (0.8, "普通区间"),
                             (0.9, "运气较好"), (0.99, "欧皇区间"), (0.999, "极端幸运")]:
        if percentile < threshold:
            return label
    return "极其罕见"


def analyze(request: AnalysisRequest, rules: RuleSet, *, options: ExactOptions | None = None,
            include_points: bool = True, progress=None, cancelled=None) -> dict:
    budget = Budget(options or ExactOptions(), cancelled)
    plan = compile_plan(request, rules)
    validation = validate_observation(request, rules, plan, check=budget.check)
    budget.check()
    graph = build_graph(plan, rules, budget, progress)
    weights = request.weights.as_units()
    actual_by_source = {source.value: {key: 0 for key in request.weights.ids} for source in Source}
    actual_up = actual_off = actual_six = 0
    for segment, observation in zip(request.plan, request.observations):
        banner = request.banner(segment.banner_id)
        for key, count in observation.counts:
            actual_by_source[segment.source.value][key] += count
            actual_six += count
            if key == banner.up_id:
                actual_up += count
            else:
                actual_off += count
    actual_characters = {key: sum(actual_by_source[source.value][key] for source in Source)
                         for key in request.weights.ids}
    actual_score = sum(weights[key] * count for key, count in actual_characters.items())
    expected_characters = {key: sum(graph.expected_by_source[source.value].get(key, 0.0) for source in Source)
                           for key in request.weights.ids}

    def increment(metric):
        def shift(event, outcome):
            if not outcome.is_six_star:
                return 0
            if metric == "weighted":
                return weights[outcome.character_id]
            if metric == "six_star_total":
                return 1
            return int(outcome.is_up) if metric == "up" else int(not outcome.is_up)
        return shift

    metrics = {}
    actuals = {"weighted": actual_score, "six_star_total": actual_six, "up": actual_up, "off": actual_off}
    metric_names = ("six_star_total",) if request.is_standard else ("weighted", "six_star_total", "up", "off")
    cached = {}
    for name in metric_names:
        shift = increment(name)
        # Different metrics may induce identical increments, e.g. 1:1 and total six stars.
        signature = tuple(tuple(shift(step.event, edge.outcome) for edge in step.edges) for step in graph.steps)
        distribution = cached.get(signature)
        if distribution is None:
            distribution = score_distribution(graph, shift, budget, name, progress)
            cached[signature] = distribution
        rank = distribution.rank(actuals[name])
        is_score = name == "weighted"
        unit = request.weights.unit if is_score else 1
        actual = actuals[name] * unit
        expected = distribution.mean_units * float(unit)
        informative = int(np.count_nonzero(distribution.support)) > 1
        metrics[name] = {
            "actual_units": actuals[name], "unit": fraction_text(unit) if is_score else "1",
            "actual": fraction_text(actual) if is_score else str(actual),
            "expected": expected, "difference_from_expected": float(actual) - expected,
            "rank": rank, "informative": informative,
            "display_band": _classification(rank["midrank"]) if informative else "此指标无法区分结果",
            "distribution": distribution.as_dict(include_points),
        }
    character_names = {character.id: character.name for banner in request.banners for character in banner.characters}
    characters = []
    for key in request.weights.ids:
        actual = actual_characters[key]
        expected = expected_characters[key]
        characters.append({"id": key, "name": character_names.get(key, "六星总数"),
            "weight": request.weights.as_text()[key], "actual": actual,
            "actual_by_source": {source.value: actual_by_source[source.value][key] for source in Source},
            "expected": expected, "expected_by_source": {
                source.value: graph.expected_by_source[source.value].get(key, 0.0) for source in Source},
            "difference_from_expected": actual - expected})
    primary = "six_star_total" if request.is_standard else "weighted"
    result = {
        "schema_version": 1, "engine_version": __version__,
        "method": "finite_state_dynamic_programming_float64",
        "rule_snapshot_id": rules.id, "rule_sha256": rules.sha256,
        "rule_source_type": json.loads(rules.canonical_json)["source_type"],
        "input_sha256": request.sha256,
        "rule_snapshot": json.loads(rules.canonical_json), "input_snapshot": json.loads(request.canonical_json),
        "runtime": {"python": platform.python_version(), "numpy": np.__version__},
        "primary_metric": primary, "metrics": metrics, "characters": characters,
        "ordinary_draws": sum(segment.count for segment in request.plan if segment.source == Source.NORMAL),
        "expedited_draws": sum(segment.count for segment in request.plan if segment.source == Source.EXPEDITED),
        "record_validation": {
            "valid": True, "mode": validation.mode,
            "possible_final_states": len(validation.final_states),
            "final_state": state_as_dict(validation.final_states[0], plan, request) if len(validation.final_states) == 1 else None,
            "path_log_probability": validation.path_log_probability,
            "final_state_used_to_condition_population": False,
        },
        "rewards": [asdict(reward) for reward in plan.rewards],
        "final_resources": plan.final_resources,
        "normal_first_up": None if request.is_standard else first_normal_up(graph, budget),
        "computation": {
            "elapsed_seconds": time.perf_counter() - budget.started,
            "events": len(plan.events), "terminal_business_states": len(graph.terminal_states),
            "peak_business_states": max((len(step.after_states) for step in graph.steps), default=1),
            "budget": asdict(budget.options), "sampling_used": False,
            "numeric_note": "确定性状态求和；使用float64并报告舍入误差界，不含蒙特卡洛抽样误差。",
        },
        "scope": {"six_star_only": True, "deterministic_rewards_in_random_score": False,
                  "demo_catalog": any(request.banner(segment.banner_id).is_demo for segment in request.plan)},
    }
    return result
