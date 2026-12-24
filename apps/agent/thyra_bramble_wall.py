"""Place Thyra's barrier on the encounter battlefield."""

from __future__ import annotations

from copy import deepcopy
from typing import TYPE_CHECKING
from uuid import uuid4

from livekit.agents.llm import ToolError

import dice
from combat_damage_results import AutomaticDamageResult
from combat_spatial import distance, position, require_spatial
from combat_state import CombatState
from combat_structures import Segment, add_wall, nearest_wall_point, touches, wall_facts
from structure_kind import StructureKind
from thyra_bramble_wall_registration import GIFT as GIFT

if TYPE_CHECKING:
    from asyncpg import Connection

    from combat_events import EventSink
    from combat_fate_rolls import PacketRolls
    from combat_participant import CombatParticipant
    from session_data import SessionData


def bramble_wall(state: CombatState | None, actor: str, *, destination: dict | None) -> tuple[CombatState, dict]:
    from patron_combat_edges import require_complete_round

    if state is None:
        raise ToolError("Bramble Wall can only be used in combat.")
    require_complete_round(state, GIFT)
    follower = state.get_participant(actor)
    if follower is None or follower.type != "player" or not follower.is_standing:
        raise ToolError("Bramble Wall requires a living acting player in this fight.")
    if destination is None:
        raise ToolError("Bramble Wall requires start and end points.")
    segment: Segment = {"start": destination["start"], "end": destination["end"]}
    start, end = segment["start"], segment["end"]
    try:
        spatial = require_spatial(state)
        if distance(start, end) > 30:
            raise ToolError("Bramble Wall can be at most 30 feet long.")
        if (start["x"], start["y"]) == (end["x"], end["y"]):
            raise ToolError("Bramble Wall requires horizontal extent.")
        origin = position(spatial, actor)
        nearest = nearest_wall_point(origin, segment)
        if distance(origin, nearest) > 30:
            raise ToolError("The nearest point of Bramble Wall must be within 30 feet.")
        for creature in state.participants:
            if not creature.is_structure and touches(position(spatial, creature.id), segment):
                raise ToolError(f"Bramble Wall cannot pass through {creature.name}.")

        updated = deepcopy(state)
        wall = add_wall(updated, f"bramble_wall_{uuid4().hex}", "Bramble Wall", start, end, kind=GIFT)
        facts, cues = wall_facts(updated, require_spatial(updated), only=wall.id)
    except ValueError as exc:
        raise ToolError(f"Cannot place Bramble Wall: {exc}") from exc

    return updated, {"wall": facts[0], "dm_cue": " ".join(["Bramble Wall rises.", *cues])}


async def apply_contact(
    session: SessionData,
    state: CombatState,
    actor: CombatParticipant,
    wall: CombatParticipant,
    facts: dict,
    *,
    conn: Connection | None,
    sink: EventSink | None,
    progress: PacketRolls | None = None,
) -> dict:
    from combat_damage import apply_attack_result

    if actor.structure_contact_round == state.round_number:
        return facts
    contact = progress.scope("structure_contact_damage").with_origin(wall.id) if progress is not None else None
    damage = (
        None
        if contact is not None and "damage_receipt" in contact.steps
        else AutomaticDamageResult(dice.roll("1d6").total, "piercing")
    )
    receipt = await apply_attack_result(
        session,
        wall,
        {"name": wall.name},
        actor,
        damage,
        actor.ac,
        combat_state=state,
        conn=conn,
        sink=sink,
        publish_roll=False,
        progress=contact,
    )
    if contact is not None and contact.paused:
        return facts
    actor.structure_contact_round = state.round_number
    return {**facts, "structure_contact_damage": receipt}


STRUCTURE_KIND = StructureKind(
    ac=19, hp=20, effects_pass_through=True, stops_hostiles=True, enemies_may_target=True, contact=apply_contact
)
