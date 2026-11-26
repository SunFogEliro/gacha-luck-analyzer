from __future__ import annotations

import math
import time
from dataclasses import dataclass
from typing import Callable

import numpy as np

from .domain import CompiledPlan, Event, ProbabilityState, Source, Transition
from .errors import AnalysisCancelled, ExactLimitError, NumericalError
from .rules import RuleSet, apply_transition, event_transitions


@dataclass(frozen=True, slots=True)
class ExactOptions:
    max_cells: int = 8_000_000
    max_states: int = 10_000
    max_seconds: float = 60.0

    def __post_init__(self):
        if type(self.max_cells) is not int or self.max_cells < 1 or type(self.max_states) is not int or self.max_states < 1:
            raise ValueError("精确资源预算必须为正整数。")
        if not math.isfinite(self.max_seconds) or self.max_seconds <= 0:
            raise ValueError("精确时间上限必须为有限正数。")


class Budget:
    def __init__(self, options: ExactOptions, cancelled: Callable[[], bool] | None = None):
        self.options = options
        self.started = time.perf_counter()
        self.cancelled = cancelled

    def check(self):
        if self.cancelled and self.cancelled():
            raise AnalysisCancelled("精确计算已停止；尚未完成的分布没有生成报告。")
        if time.perf_counter() - self.started > self.options.max_seconds:
            raise ExactLimitError("精确计算达到时间上限；可调大--max-seconds，尚未截断或近似分布。")


@dataclass(frozen=True, slots=True)
class Edge:
    source: int
    target: int
    outcome: Transition
    probability: float


@dataclass(frozen=True, slots=True)
class GraphStep:
    event: Event
    before_states: tuple[ProbabilityState, ...]
    after_states: tuple[ProbabilityState, ...]
    edges: tuple[Edge, ...]


@dataclass(frozen=True, slots=True)
class TransitionGraph:
    steps: tuple[GraphStep, ...]
    terminal_states: tuple[ProbabilityState, ...]
    expected_by_source: dict[str, dict[str, float]]
    terminal_probabilities: tuple[float, ...]


def build_graph(plan: CompiledPlan, rules: RuleSet, budget: Budget,
                progress: Callable[[str, int, int, int], None] | None = None) -> TransitionGraph:
    states = (plan.initial_state,)
    masses = np.ones(1, dtype=np.float64)
    steps = []
    expectations = {source.value: {} for source in Source}
    for index, event in enumerate(plan.events):
        budget.check()
        after = []
        locations = {}
        edges = []
        for source, state in enumerate(states):
            for branch in event_transitions(rules, event, state):
                destination = apply_transition(state, event, branch)
                if destination not in locations:
                    locations[destination] = len(after)
                    after.append(destination)
                    if len(after) > budget.options.max_states:
                        raise ExactLimitError("跨池精确状态超过--max-states预算，未丢弃任何尾部概率。")
                edges.append(Edge(source, locations[destination], branch, float(branch.probability)))
        following = np.zeros(len(after), dtype=np.float64)
        expected = expectations[event.source.value]
        for edge in edges:
            mass = masses[edge.source] * edge.probability
            following[edge.target] += mass
            if edge.outcome.character_id is not None:
                key = edge.outcome.character_id
                expected[key] = expected.get(key, 0.0) + float(mass)
        steps.append(GraphStep(event, states, tuple(after), tuple(edges)))
        states, masses = tuple(after), following
        if progress:
            progress("state_graph", index + 1, len(plan.events), len(states))
    return TransitionGraph(tuple(steps), states, expectations, tuple(float(value) for value in masses))


@dataclass(frozen=True, slots=True)
class DiscreteDistribution:
    probabilities: np.ndarray
    support: np.ndarray
    arithmetic_error_bound: float
    operations: int

    @property
    def mass(self) -> float:
        return math.fsum(float(value) for value in self.probabilities)

    @property
    def mean_units(self) -> float:
        return float(np.dot(np.arange(self.probabilities.size, dtype=np.float64), self.probabilities))

    def rank(self, target: int) -> dict:
        if target < 0:
            raise ValueError("target must be nonnegative")
        length = self.probabilities.size
        low = math.fsum(float(value) for value in self.probabilities[:target])
        tied = float(self.probabilities[target]) if target < length else 0.0
        high = math.fsum(float(value) for value in self.probabilities[target + 1:])
        mid = low + 0.5 * tied
        error = self.arithmetic_error_bound
        return {
            "lower": min(1.0, max(0.0, low)), "tied": tied,
            "higher": min(1.0, max(0.0, high)), "midrank": min(1.0, max(0.0, mid)),
            "top_midrank": min(1.0, max(0.0, 1 - mid)),
            "lower_structurally_zero": not bool(np.any(self.support[:target])),
            "higher_structurally_zero": not bool(np.any(self.support[target + 1:])),
            "midrank_arithmetic_interval": [max(0.0, mid - error), min(1.0, mid + error)],
            "zero_higher_upper_bound": 0.0 if not np.any(self.support[target + 1:]) else error if high == 0 else None,
        }

    def as_dict(self, include_points: bool = True) -> dict:
        numerical_points = np.flatnonzero(self.probabilities)
        result = {
            "mass": self.mass, "mass_residual": abs(self.mass - 1),
            "arithmetic_error_bound": self.arithmetic_error_bound,
            "statistical_confidence_interval": None,
            "reachable_scores": int(np.count_nonzero(self.support)),
            "underflowed_reachable_scores": int(np.count_nonzero(self.support & (self.probabilities == 0))),
        }
        if include_points:
            result["points"] = [[int(key), float(self.probabilities[key])] for key in numerical_points]
        return result


def _arithmetic_bound(operations: int) -> float:
    # Nonnegative finite-state summation: gamma_n bounds accumulated relative
    # roundoff. Count conversions, products and additions conservatively; add a
    # normal-minimum allowance for every operation that could underflow.
    unit = np.finfo(np.float64).eps / 2
    n = max(1, operations * 4)
    if n * unit >= 0.01:
        raise NumericalError("浮点运算量已超过本精确计算器的误差预算。")
    return float(n * unit / (1 - n * unit) + n * np.finfo(np.float64).tiny)


def score_distribution(graph: TransitionGraph, shifts: Callable[[Event, Transition], int], budget: Budget,
                       name: str = "weighted", progress=None) -> DiscreteDistribution:
    current = np.ones((1, 1), dtype=np.float64)
    support = np.ones((1, 1), dtype=np.bool_)
    operations = 0
    for index, step in enumerate(graph.steps):
        budget.check()
        grouped = {}
        for edge in step.edges:
            shift = shifts(step.event, edge.outcome)
            if type(shift) is not int or shift < 0:
                raise ValueError("score increments must be nonnegative integers")
            key = (edge.source, edge.target, shift)
            grouped[key] = grouped.get(key, 0.0) + edge.probability
        width = current.shape[1]
        next_width = width + max((key[2] for key in grouped), default=0)
        cells = len(step.after_states) * next_width
        if cells > budget.options.max_cells:
            raise ExactLimitError(f"{name}精确分布需要{cells}个单元，超过--max-cells预算；未舍入权重或删去小概率。")
        following = np.zeros((len(step.after_states), next_width), dtype=np.float64)
        next_support = np.zeros_like(following, dtype=np.bool_)
        for (source, target, shift), probability in grouped.items():
            following[target, shift:shift + width] += current[source] * probability
            next_support[target, shift:shift + width] |= support[source]
            operations += 3 * width + 2
        operations += len(step.edges)
        current, support = following, next_support
        if progress:
            progress(name, index + 1, len(graph.steps), len(step.after_states))
    probabilities = current.sum(axis=0)
    reachable = support.any(axis=0)
    operations += int(current.size)
    bound = _arithmetic_bound(operations)
    if not np.all(np.isfinite(probabilities)) or np.any(probabilities < 0):
        raise NumericalError("精确分布包含无效概率。")
    mass = math.fsum(float(value) for value in probabilities)
    if abs(mass - 1) > max(bound, 1e-12):
        raise NumericalError(f"精确分布概率质量不守恒：{mass}。")
    probabilities.flags.writeable = False
    reachable.flags.writeable = False
    return DiscreteDistribution(probabilities, reachable, bound, operations)


def first_normal_up(graph: TransitionGraph, budget: Budget) -> dict:
    survival = np.ones(1, dtype=np.float64)
    reachable = np.ones(1, dtype=np.bool_)
    pmf = []
    restricted_mean = 0.0
    normal_count = 0
    hit_time_sum = 0.0
    for step in graph.steps:
        budget.check()
        normal = step.event.source == Source.NORMAL
        if normal:
            normal_count += 1
            restricted_mean += float(survival.sum())
        following = np.zeros(len(step.after_states), dtype=np.float64)
        next_reachable = np.zeros(len(step.after_states), dtype=np.bool_)
        hit = 0.0
        for edge in step.edges:
            mass = survival[edge.source] * edge.probability
            if normal and edge.outcome.is_up:
                hit += float(mass)
            else:
                following[edge.target] += mass
                next_reachable[edge.target] |= reachable[edge.source]
        survival, reachable = following, next_reachable
        if normal:
            pmf.append({"normal_draw": normal_count, "event": step.event.index + 1,
                        "banner_id": step.event.banner.id, "probability": hit})
            hit_time_sum += normal_count * hit
    unhit = float(survival.sum())
    certain = not bool(np.any(reachable))
    return {
        "metric": "first_normal_up_within_this_plan", "normal_horizon": normal_count,
        "pmf": pmf, "right_censored_probability": unhit,
        "certain_within_plan": certain,
        "restricted_mean_normal_draws": restricted_mean,
        "expected_normal_draws": restricted_mean if certain else None,
        "conditional_mean_if_hit": hit_time_sum / (1 - unhit) if unhit < 1 - 1e-15 else None,
        "expedited_up_does_not_count_as_normal_up": True,
    }
