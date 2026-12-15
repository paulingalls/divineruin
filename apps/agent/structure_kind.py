"""Rules a pack supplies for a registered wall kind."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from asyncpg import Connection

    from combat_events import EventSink
    from combat_fate_rolls import PacketRolls
    from combat_participant import CombatParticipant
    from combat_state import CombatState
    from session_data import SessionData


class StructureContact(Protocol):
    async def __call__(
        self,
        session: SessionData,
        state: CombatState,
        actor: CombatParticipant,
        wall: CombatParticipant,
        facts: dict,
        *,
        conn: Connection | None,
        sink: EventSink | None,
        progress: PacketRolls | None,
    ) -> dict: ...


@dataclass(frozen=True)
class StructureKind:
    ac: int
    hp: int
    effects_pass_through: bool
    stops_hostiles: bool
    enemies_may_target: bool
    contact: StructureContact
