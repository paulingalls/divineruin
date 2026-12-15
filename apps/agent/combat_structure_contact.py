"""Settle movement and dispatch contact to the registered structure kind."""

from __future__ import annotations

from typing import TYPE_CHECKING

import ability_registry

if TYPE_CHECKING:
    from asyncpg import Connection

    from combat_events import EventSink
    from combat_fate_rolls import PacketRolls, PhaseRolls
    from combat_participant import CombatParticipant
    from combat_state import CombatState
    from declarations import Declaration
    from session_data import SessionData


async def apply_contact(
    session: SessionData,
    state: CombatState,
    actor: CombatParticipant,
    facts: dict,
    *,
    conn: Connection | None,
    sink: EventSink | None,
    progress: PacketRolls | None = None,
) -> dict:
    wall_id = facts.get("structure_contact_id")
    if wall_id is None:
        return facts
    wall = state.get_participant(wall_id)
    if wall is None or (role := ability_registry.structure_kind(wall.structure_kind)) is None:
        raise ValueError(f"Unknown contact structure {wall_id!r}")
    return await role.contact(session, state, actor, wall, facts, conn=conn, sink=sink, progress=progress)


async def resolve_move(
    session: SessionData,
    state: CombatState,
    actor: CombatParticipant,
    declaration: Declaration,
    *,
    conn: Connection | None,
    sink: EventSink | None,
    progress: PacketRolls | None,
) -> dict:
    from combat_spatial_declarations import resolve_traversal

    previous = progress.steps.pop("structure_move", None) if progress is not None else None
    facts = previous
    if facts is None:
        traversal = progress.scope("traversal") if progress is not None else None
        facts = await resolve_traversal(session, state, actor, declaration, progress=traversal)
        if facts is None:
            return {}
    result = await apply_contact(session, state, actor, facts, conn=conn, sink=sink, progress=progress)
    if progress is not None and progress.paused:
        progress.steps["structure_move"] = facts
    return result


async def resolve_held_contact(
    session: SessionData,
    state: CombatState,
    actor: CombatParticipant,
    movement: dict,
    head: dict,
    *,
    fate_rolls: PhaseRolls | None,
    packet_deps: dict,
) -> dict | None:
    if "structure_contact_id" not in movement:
        return movement
    from combat_fate_rolls import PacketRolls

    progress = None
    if fate_rolls is not None and (session.fate_lock.locked() or head.get("roll_steps")):
        progress = PacketRolls(
            fate_rolls, head.setdefault("roll_steps", {}), packet_deps["queries"], packet_deps["conn"]
        )
    result = await apply_contact(
        session, state, actor, movement, conn=packet_deps["conn"], sink=packet_deps["sink"], progress=progress
    )
    return None if progress is not None and progress.paused else result
