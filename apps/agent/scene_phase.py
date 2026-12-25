"""Collect scene cues on the transaction that resolves a combat phase."""

from types import ModuleType
from typing import TYPE_CHECKING

import event_triggers

if TYPE_CHECKING:
    from asyncpg import Connection

    from combat_state import CombatState
    from session_data import SessionData


async def resolve(session: SessionData, state: CombatState, *, queries: ModuleType, conn: Connection) -> dict[str, str]:
    pending = event_triggers.PendingEvents()
    await event_triggers.settle(
        session,
        "phase_resolved",
        state.location_id,
        pending,
        conn=conn,
        encounter_id=state.encounter_id,
        queries=queries,
    )
    return pending.residue
