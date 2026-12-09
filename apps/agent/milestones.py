"""Load specialization forks and passive milestone grants for progression."""

import json
import logging
from dataclasses import dataclass
from typing import Literal

from world_schema import validate_world_row

logger = logging.getLogger("divineruin.milestones")

MilestoneTier = Literal["identity", "power", "mastery", "legend"]
MilestoneKind = Literal["specialization_fork", "auto_grant"]


@dataclass(frozen=True)
class SpecializationOption:
    id: str
    name: str
    description: str


@dataclass(frozen=True)
class Grant:
    name: str
    effect: str
    flag: str | None  # combat-math marker (e.g. extra_attack) set in players.data; null if narrative-only


@dataclass(frozen=True)
class Milestone:
    id: str
    archetype_id: str
    tier: MilestoneTier
    level: int
    kind: MilestoneKind
    patron_deferred: bool
    specialization_options: tuple[SpecializationOption, ...]
    grant: Grant | None
    narration_cue: str


# Module-level runtime-loaded milestones, keyed by milestone id. Populated by
# load_milestones() at startup, or by set_milestones() in tests.
_milestones: dict[str, Milestone] = {}


def parse_milestone_row(milestone_id: str, data: dict) -> Milestone:
    validate_world_row("archetype_milestones", "archetype_milestones.json", milestone_id, data)
    grant = data["grant"]
    return Milestone(
        id=milestone_id,
        archetype_id=data["archetype_id"],
        tier=data["tier"],
        level=int(data["level"]),
        kind=data["kind"],
        patron_deferred=data["patron_deferred"],
        specialization_options=tuple(
            SpecializationOption(id=option["id"], name=option["name"], description=option["description"])
            for option in data["specialization_options"]
        ),
        grant=None if grant is None else Grant(name=grant["name"], effect=grant["effect"], flag=grant["flag"]),
        narration_cue=data["narration_cue"],
    )


def set_milestones(config: dict[str, Milestone]) -> None:
    """Test seam: populate _milestones directly without going through the DB."""
    _milestones.clear()
    _milestones.update(config)


def get_milestone(milestone_id: str) -> Milestone:
    """Return the milestone for an id. Raises ValueError if not loaded/unknown."""
    if milestone_id not in _milestones:
        raise ValueError(f"Unknown milestone: {milestone_id!r}")
    return _milestones[milestone_id]


def get_archetype_milestones(archetype_id: str) -> tuple[Milestone, ...]:
    """Return all loaded milestones for an archetype, in load order.

    Empty tuple when the archetype has none loaded (e.g. an unknown id). Callers
    filter by level (e.g. the L5 specialization fork vs the L10/15/20 auto-grants).
    """
    return tuple(m for m in _milestones.values() if m.archetype_id == archetype_id)


def get_milestone_by_level(archetype_id: str, level: int) -> Milestone | None:
    """Return the archetype's milestone at a given level, or None if there is none.

    Canonical by-level lookup shared by the select verb (the L5 fork / explicit tier)
    and _award_xp_core's auto-grant loop, so the level-match predicate lives in one
    place. Each archetype has at most one milestone per level (L5/10/15/20).
    """
    return next(
        (m for m in _milestones.values() if m.archetype_id == archetype_id and m.level == level),
        None,
    )


def is_selectable_fork(milestone: Milestone) -> bool:
    """True when a milestone is a specialization fork the engine can present now.

    Single source of the present-this-fork predicate. Patron-driven forks
    (Cleric/Paladin/Oracle) are patron_deferred until the Patron system arrives
    (Phase 8) and cannot be surfaced as a pending choice yet, so they are False
    here. Shared by _award_xp_core's level-crossing loop (progression_tools).
    """
    return milestone.kind == "specialization_fork" and not milestone.patron_deferred


def is_loaded() -> bool:
    """True once the milestones have been populated (startup load or test seam)."""
    return bool(_milestones)


async def load_milestones() -> None:
    """Load the archetype milestones from the DB into _milestones.

    Called from agent.py (dm_session, guarded) and async_worker.py startup. Fails
    loud if the query or a row errors. Builds a local dict then swaps in one
    synchronous step (no await between), so a malformed row fails loud WITHOUT
    wiping an already-loaded map and a concurrent get_milestone never observes a
    half-populated map.
    """
    import db

    pool = await db.get_pool()
    rows = await pool.fetch("SELECT id, data FROM archetype_milestones")
    loaded: dict[str, Milestone] = {}
    for row in rows:
        data = json.loads(row["data"]) if isinstance(row["data"], str) else row["data"]
        loaded[row["id"]] = parse_milestone_row(row["id"], data)
    _milestones.clear()
    _milestones.update(loaded)
    logger.info("Loaded %d archetype milestones", len(_milestones))
