from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from fractions import Fraction


SIX_STAR = "__six_star__"


class PoolType(StrEnum):
    CHARTERED = "chartered"
    RECONSTRUCTION = "reconstruction"
    STANDARD = "standard"


class Source(StrEnum):
    NORMAL = "normal"
    EXPEDITED = "expedited"


@dataclass(frozen=True, slots=True)
class Character:
    id: str
    name: str
    kind: str


@dataclass(frozen=True, slots=True)
class Banner:
    id: str
    name: str
    pool_type: PoolType
    version: str
    characters: tuple[Character, ...]
    up_id: str | None
    family_id: str | None = None
    next_banner_id: str | None = None
    source_urls: tuple[str, ...] = ()
    is_demo: bool = False

    @property
    def scope(self) -> str:
        if self.pool_type == PoolType.RECONSTRUCTION:
            return f"reconstruction:{self.family_id}"
        if self.pool_type == PoolType.CHARTERED:
            return f"chartered:{self.id}"
        return "standard"

    @property
    def eligible_ids(self) -> tuple[str, ...]:
        return tuple(character.id for character in self.characters) if self.up_id else (SIX_STAR,)


@dataclass(frozen=True, slots=True)
class Segment:
    banner_id: str
    source: Source
    count: int
    funding: str = "external"


@dataclass(frozen=True, slots=True)
class ScopeInitial:
    normal_count: int
    guarantee_pending: bool | None
    expedited_remaining: int
    book_pending: bool


@dataclass(frozen=True, slots=True)
class ProbabilityState:
    pity: tuple[int, int, int]
    fulfilled: tuple[bool, ...]


@dataclass(frozen=True, slots=True)
class Event:
    index: int
    segment_index: int
    position: int
    banner: Banner
    source: Source
    pity_index: int
    guarantee_index: int | None
    normal_count_before: int
    ordinary_index: int | None


@dataclass(frozen=True, slots=True)
class Transition:
    probability: Fraction
    character_id: str | None
    is_up: bool
    next_pity: int
    fulfilled: bool
    trigger: str

    @property
    def is_six_star(self) -> bool:
        return self.character_id is not None


@dataclass(frozen=True, slots=True)
class Reward:
    event_index: int
    banner_id: str
    scope: str
    kind: str
    amount: int
    target_banner_id: str | None = None


@dataclass(frozen=True, slots=True)
class CompiledPlan:
    events: tuple[Event, ...]
    initial_state: ProbabilityState
    guarantee_scopes: tuple[str, ...]
    rewards: tuple[Reward, ...]
    final_resources: dict
    segment_ranges: tuple[tuple[int, int], ...]
