from __future__ import annotations

import math
from dataclasses import dataclass

from .domain import CompiledPlan, PoolType, ProbabilityState
from .errors import ExactLimitError, ImpossibleRecord
from .input import AnalysisRequest
from .plan import PITY_INDEX
from .rules import RuleSet, apply_transition, event_transitions


@dataclass(frozen=True, slots=True)
class RecordValidation:
    mode: str
    final_states: tuple[ProbabilityState, ...]
    path_log_probability: float | None


def state_as_dict(state: ProbabilityState, plan: CompiledPlan, request: AnalysisRequest) -> dict:
    return {
        "pity": {kind.value: state.pity[PITY_INDEX[kind]] for kind, _ in request.pity},
        "guarantee_pending": {key: not state.fulfilled[i] for i, key in enumerate(plan.guarantee_scopes)},
    }


def _matches_final(state: ProbabilityState, request: AnalysisRequest, plan: CompiledPlan) -> bool:
    return all(state.pity[PITY_INDEX[kind]] == value for kind, value in request.final_pity) and all(
        (not state.fulfilled[plan.guarantee_scopes.index(key)]) == pending for key, pending in request.final_pending)


def validate_observation(request: AnalysisRequest, rules: RuleSet, plan: CompiledPlan,
                         max_states: int = 300000, check=None) -> RecordValidation:
    """Boolean reachability, independent of floating score probabilities.

    Final-state declarations validate the record; they never condition the reference population.
    """
    if request.observation_mode == "full":
        state = plan.initial_state
        log_probability = 0.0
        for observation, (start, end) in zip(request.observations, plan.segment_ranges):
            records = {record.pull: record for record in observation.records}
            for event in plan.events[start:end]:
                if check:
                    check()
                record = records.get(event.position)
                character = record.character_id if record else None
                branch = next((branch for branch in event_transitions(rules, event, state)
                               if branch.character_id == character), None)
                if branch is None:
                    raise ImpossibleRecord(f"第{event.segment_index + 1}段第{event.position}抽与保底机制冲突。")
                if record and record.trigger is not None and record.trigger != branch.trigger:
                    raise ImpossibleRecord(f"第{event.segment_index + 1}段第{event.position}抽的保底标志不一致，应为{branch.trigger}。")
                if record and record.is_up is not None and record.is_up != branch.is_up:
                    raise ImpossibleRecord(f"第{event.segment_index + 1}段第{event.position}抽UP身份与当时卡池不符。")
                log_probability += math.log(float(branch.probability))
                state = apply_transition(state, event, branch)
        if not _matches_final(state, request, plan):
            raise ImpossibleRecord("所填最终垫抽或UP保障状态与完整记录重放不符。")
        return RecordValidation("full", (state,), log_probability)

    allowed = {plan.initial_state}
    for index, (observation, segment, bounds) in enumerate(zip(request.observations, request.plan, plan.segment_ranges)):
        banner = request.banner(segment.banner_id)
        counts = dict(observation.counts)
        target_up = counts.get(banner.up_id, 0) if banner.up_id else 0
        target_off = sum(counts.values()) - target_up
        active = {(state, 0, 0) for state in allowed}
        start, end = bounds
        for number, event in enumerate(plan.events[start:end], 1):
            if check:
                check()
            remaining = segment.count - number
            following = set()
            for state, up, off in active:
                # Identities with the same UP status have identical state effects.
                unique = set()
                for branch in event_transitions(rules, event, state):
                    new_up = up + int(branch.is_six_star and branch.is_up)
                    new_off = off + int(branch.is_six_star and not branch.is_up)
                    if new_up > target_up or new_off > target_off:
                        continue
                    if target_up - new_up + target_off - new_off > remaining:
                        continue
                    unique.add((apply_transition(state, event, branch), new_up, new_off))
                following.update(unique)
                if len(following) > max_states:
                    raise ExactLimitError("汇总记录的可达性校验超过状态预算；请提供六星出货抽数以直接重放。")
            active = following
            if not active:
                raise ImpossibleRecord(f"第{index + 1}段的出货数量无法满足80/120保底及初始状态。")
        allowed = {state for state, up, off in active if up == target_up and off == target_off}
        if not allowed:
            raise ImpossibleRecord(f"第{index + 1}段的出货数量不可能。")
    allowed = {state for state in allowed if _matches_final(state, request, plan)}
    if not allowed:
        raise ImpossibleRecord("最终垫抽或UP保障状态与汇总数量不存在一致的抽取路径。")
    return RecordValidation("counts", tuple(sorted(allowed, key=lambda state: (state.pity, state.fulfilled))), None)
