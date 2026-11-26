from __future__ import annotations

from dataclasses import asdict

from .domain import CompiledPlan, Event, PoolType, ProbabilityState, Reward, Source
from .errors import InputError
from .input import AnalysisRequest
from .rules import RuleSet


PITY_INDEX = {PoolType.CHARTERED: 0, PoolType.RECONSTRUCTION: 1, PoolType.STANDARD: 2}


def compile_plan(request: AnalysisRequest, rules: RuleSet) -> CompiledPlan:
    initial = dict(request.scopes)
    used = {request.banner(segment.banner_id).scope for segment in request.plan}
    scopes = tuple(sorted(key for key in used if key != "standard"))
    guarantee_index = {key: index for index, key in enumerate(scopes)}
    pity = [0, 0, 0]
    for kind, value in request.pity:
        pity[PITY_INDEX[kind]] = value
    state = ProbabilityState(tuple(pity), tuple(not initial[key].guarantee_pending for key in scopes))
    resources = {key: {"normal_count": value.normal_count, "expedited_remaining": value.expedited_remaining,
                       "book_pending": value.book_pending} for key, value in initial.items()}
    tickets = dict(request.tickets)
    rewards = []
    events = []
    ranges = []
    current_chartered = None
    expired = set()
    ordinary_index = 0
    for segment_index, segment in enumerate(request.plan):
        banner = request.banner(segment.banner_id)
        if banner.pool_type == PoolType.CHARTERED:
            if banner.id in expired:
                raise InputError(f"特许池{banner.id}已在切换到后一期时结束，不能再次抽取。")
            if current_chartered is not None and current_chartered != banner.id:
                previous = request.banner(current_chartered)
                resources[previous.scope]["expedited_remaining"] = 0
                tickets[current_chartered] = 0
                expired.add(current_chartered)
            current_chartered = banner.id
            for previous in request.banners:
                if previous.next_banner_id == banner.id and previous.scope in resources and resources[previous.scope]["book_pending"]:
                    amount = rules.policy(previous.pool_type).book_tickets
                    tickets[banner.id] = tickets.get(banner.id, 0) + amount
                    resources[previous.scope]["book_pending"] = False
                    rewards.append(Reward(len(events), previous.id, previous.scope, "book_converted", amount, banner.id))
        policy = rules.policy(banner.pool_type)
        scope_resources = resources[banner.scope]
        start = len(events)
        for position in range(1, segment.count + 1):
            before = scope_resources["normal_count"]
            if segment.source == Source.EXPEDITED:
                if scope_resources["expedited_remaining"] <= 0:
                    raise InputError(f"第{segment_index + 1}段加急余额不足；不能把普通抽计作加急。")
                scope_resources["expedited_remaining"] -= 1
            elif segment.funding == "book_ticket":
                if tickets.get(banner.id, 0) <= 0:
                    raise InputError(f"{banner.id}没有足够的下一期专有寻访凭证。")
                tickets[banner.id] -= 1
            if segment.source == Source.NORMAL:
                ordinary_index += 1
            events.append(Event(len(events), segment_index, position, banner, segment.source,
                PITY_INDEX[banner.pool_type], guarantee_index.get(banner.scope), before,
                ordinary_index if segment.source == Source.NORMAL else None))
            if segment.source == Source.NORMAL:
                total = before + 1
                scope_resources["normal_count"] = total
                if total in policy.expedited_milestones:
                    scope_resources["expedited_remaining"] += policy.expedited_per_milestone
                    rewards.append(Reward(len(events), banner.id, banner.scope, "expedited_granted", policy.expedited_per_milestone))
                if policy.book_milestone is not None and total == policy.book_milestone:
                    scope_resources["book_pending"] = True
                    rewards.append(Reward(len(events), banner.id, banner.scope, "intelligence_book", 1, banner.next_banner_id))
                if policy.token_period and total % policy.token_period == 0:
                    rewards.append(Reward(len(events), banner.id, banner.scope, "up_token", 1))
        ranges.append((start, len(events)))
    return CompiledPlan(tuple(events), state, scopes, tuple(rewards),
                        {"scopes": resources, "tickets": tickets, "expired_chartered": sorted(expired)}, tuple(ranges))
