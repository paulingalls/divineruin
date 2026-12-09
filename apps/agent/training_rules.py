"""Training cycle state machine — 5-state async training.

States: initiated → running_first_half → awaiting_decision → running_second_half → complete

All rules functions are pure/sync. Config is loaded from the DB at worker
startup via load_training_activity_types() (async), or injected via
set_training_activity_types() in tests.
"""

import json
import logging
import random
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

from world_schema import validate_world_row

# ── Types ──────────────────────────────────────────────────────────────

MicroBonus = dict[str, str | int | float | bool]

TrainingActivityType = Literal[
    "spell_cantrip",
    "spell_minor",
    "spell_standard",
    "spell_major",
    "spell_supreme",
    "recipe_study",
    "technique_base",
    "technique_mentor",
    "technique_mentor_variant",
    "skill_practice",
]

TrainingState = Literal[
    "initiated",
    "running_first_half",
    "awaiting_decision",
    "running_second_half",
    "complete",
]


# ── Config dataclasses ─────────────────────────────────────────────────


@dataclass(frozen=True)
class DurationRange:
    first_half_min: int  # seconds
    first_half_max: int
    second_half_min: int
    second_half_max: int


@dataclass(frozen=True)
class DecisionOption:
    id: str
    label: str
    micro_bonus: MicroBonus


@dataclass(frozen=True)
class MidpointDecision:
    prompt: str
    options: list[DecisionOption]


@dataclass(frozen=True)
class ActivityTypeConfig:
    """Per-activity-type config: timing + midpoint decision (+ spell learn-cycle count).

    Named fields rather than a bare tuple — callers read `.duration` / `.decision`
    instead of unpacking positionally. `cycles_required` is the data-driven
    tier→cycles count (story-004); only spell tiers carry one, so it is None for
    recipe/technique/skill types.
    """

    duration: DurationRange
    decision: MidpointDecision
    cycles_required: int | None = None


# ── Result dataclasses ─────────────────────────────────────────────────


@dataclass(frozen=True)
class TrainingCycleInit:
    state: TrainingState
    first_half_seconds: int
    decision_at: datetime


@dataclass(frozen=True)
class MidpointResult:
    state: TrainingState
    second_half_seconds: int
    completes_at: datetime
    micro_bonus: MicroBonus
    decision_id: str


@dataclass(frozen=True)
class CompletionResult:
    state: TrainingState
    counter_increment: int
    micro_bonus: MicroBonus


# ── Duration config (hours → seconds) ─────────────────────────────────


# Module-level runtime-loaded config. Populated by load_training_activity_types()
# at worker startup, or by set_training_activity_types() in tests.
# TRAINING_ACTIVITY_CONFIG is kept as a live alias for backward compatibility
# with existing test imports.
_activity_types: dict[str, ActivityTypeConfig] = {}
TRAINING_ACTIVITY_CONFIG = _activity_types

logger = logging.getLogger("divineruin.training")


def parse_activity_type_row(activity_type_id: str, data: dict) -> ActivityTypeConfig:
    validate_world_row("training_activity_types", "training_activity_types.json", activity_type_id, data)
    duration = DurationRange(
        first_half_min=int(data["first_half_min_seconds"]),
        first_half_max=int(data["first_half_max_seconds"]),
        second_half_min=int(data["second_half_min_seconds"]),
        second_half_max=int(data["second_half_max_seconds"]),
    )
    if duration.first_half_min > duration.first_half_max or duration.second_half_min > duration.second_half_max:
        raise ValueError(f"training_activity_types[{activity_type_id}] minimum duration exceeds maximum")
    decision = data["midpoint_decision"]
    options = [
        DecisionOption(id=option["id"], label=option["label"], micro_bonus=option["micro_bonus"])
        for option in decision["options"]
    ]
    cycles = int(data["cycles_required"]) if "cycles_required" in data else None
    return ActivityTypeConfig(
        duration=duration, decision=MidpointDecision(prompt=decision["prompt"], options=options), cycles_required=cycles
    )


def set_training_activity_types(
    config: dict[str, ActivityTypeConfig],
) -> None:
    """Test seam: populate _activity_types directly without going through the DB."""
    _activity_types.clear()
    _activity_types.update(config)


def get_activity_type_config(
    activity_type: str,
) -> ActivityTypeConfig:
    """Return the ActivityTypeConfig for a training activity type.

    Raises ValueError if the type is not loaded.
    """
    if activity_type not in _activity_types:
        raise ValueError(f"Unknown training activity type: {activity_type!r}")
    return _activity_types[activity_type]


def get_cycles_required(activity_type: str) -> int:
    """Training cycles needed to complete a multi-cycle training track (story-004).

    Data-driven from training_activity_types.json: spell tiers (Cantrip 1 /
    Minor 2 / Standard 3 / Major 5 / Supreme 8) and mentor variants
    (technique_mentor_variant 3). Fails loud on an unknown type or a type with no
    cycle count — single-session types do not carry one, and a multi-cycle caller
    must never silently default.
    """
    config = get_activity_type_config(activity_type)  # raises ValueError on unknown
    if config.cycles_required is None:
        raise ValueError(f"training activity {activity_type!r} has no cycles_required")
    return config.cycles_required


async def load_training_activity_types() -> None:
    """Load training activity type config from the DB into _activity_types.

    Called from async_worker startup. Fails loud if the query errors —
    the rules engine depends on this map being populated.
    """
    import db

    pool = await db.get_pool()
    rows = await pool.fetch("SELECT id, data FROM training_activity_types")
    config = {}
    for row in rows:
        data = json.loads(row["data"]) if isinstance(row["data"], str) else row["data"]
        config[row["id"]] = parse_activity_type_row(row["id"], data)
    set_training_activity_types(config)
    logger.info("Loaded %d training activity types", len(_activity_types))


# ── Public functions ───────────────────────────────────────────────────


def validate_training_activity_type(activity_type: str) -> bool:
    return activity_type in TRAINING_ACTIVITY_CONFIG


def start_training_cycle(
    activity_type: TrainingActivityType,
    start_time: datetime,
    rng: random.Random | None = None,
) -> TrainingCycleInit:
    if activity_type not in TRAINING_ACTIVITY_CONFIG:
        raise ValueError(f"Unknown training activity type: {activity_type!r}")

    r = rng or random.Random()
    dur = TRAINING_ACTIVITY_CONFIG[activity_type].duration
    first_half = r.randint(dur.first_half_min, dur.first_half_max)
    decision_at = start_time + timedelta(seconds=first_half)

    return TrainingCycleInit(
        state="running_first_half",
        first_half_seconds=first_half,
        decision_at=decision_at,
    )


def get_midpoint_decision(activity_type: TrainingActivityType) -> MidpointDecision:
    if activity_type not in TRAINING_ACTIVITY_CONFIG:
        raise ValueError(f"Unknown training activity type: {activity_type!r}")
    return TRAINING_ACTIVITY_CONFIG[activity_type].decision


def resolve_midpoint_decision(
    activity_type: TrainingActivityType,
    decision_id: str,
    decision_time: datetime,
    rng: random.Random | None = None,
) -> MidpointResult:
    if activity_type not in TRAINING_ACTIVITY_CONFIG:
        raise ValueError(f"Unknown training activity type: {activity_type!r}")

    config = TRAINING_ACTIVITY_CONFIG[activity_type]
    dur, decision = config.duration, config.decision
    chosen = next((o for o in decision.options if o.id == decision_id), None)
    if chosen is None:
        valid_ids = [o.id for o in decision.options]
        raise ValueError(f"Invalid decision {decision_id!r} for {activity_type}. Valid: {valid_ids}")

    r = rng or random.Random()
    second_half = r.randint(dur.second_half_min, dur.second_half_max)
    completes_at = decision_time + timedelta(seconds=second_half)

    return MidpointResult(
        state="running_second_half",
        second_half_seconds=second_half,
        completes_at=completes_at,
        micro_bonus=chosen.micro_bonus,
        decision_id=decision_id,
    )


def complete_training_cycle(
    activity_type: TrainingActivityType,
    decision_id: str,
) -> CompletionResult:
    if activity_type not in TRAINING_ACTIVITY_CONFIG:
        raise ValueError(f"Unknown training activity type: {activity_type!r}")

    decision = TRAINING_ACTIVITY_CONFIG[activity_type].decision
    chosen = next((o for o in decision.options if o.id == decision_id), None)
    if chosen is None:
        valid_ids = [o.id for o in decision.options]
        raise ValueError(f"Invalid decision {decision_id!r} for {activity_type}. Valid: {valid_ids}")

    micro_bonus = chosen.micro_bonus

    # Skill practice counter depends on decision
    if activity_type == "skill_practice":
        # Fundamentals: +2 counter; Advanced: +1 counter
        counter_increment = 2 if micro_bonus.get("type") == "fundamentals" else 1
    else:
        counter_increment = 0

    return CompletionResult(
        state="complete",
        counter_increment=counter_increment,
        micro_bonus=micro_bonus,
    )
