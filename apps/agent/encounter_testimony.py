"""An authored witness and the encounter participants named in their testimony."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any, cast

if TYPE_CHECKING:
    from asyncpg import Connection

    from combat_state import CombatState


@dataclass
class Testimony:
    witness: str
    accused: list[str]

    @classmethod
    def from_dict(cls, row: object, label: str) -> Testimony:
        from world_schema import validate_world_row

        validate_world_row("encounter_template", "combat state", label, row, definition="testimony")
        data = cast(dict, row)
        return cls(data["witness"], list(data["accused"]))


def require_entry_instant(value: object, combat_id: str) -> datetime:
    try:
        if not isinstance(value, str):
            raise ValueError("Expected ISO datetime text")
        instant = datetime.fromisoformat(value)
        if instant.utcoffset() is None:
            raise ValueError("Expected a timezone")
    except ValueError as exc:
        raise ValueError(f"Combat {combat_id!r} has testimony without a valid entry instant") from exc
    return instant


async def witness_present_at(
    witness_id: str, location_id: str, instant: datetime, *, queries: Any, conn: Connection | None = None
) -> bool:
    present = await queries.get_npcs_at_location(location_id, conn=conn, instant=instant)
    return any(npc["id"] == witness_id for npc in present)


async def witnessed_accusation(state: CombatState, subject_id: str, *, queries: Any, conn: Connection | None) -> bool:
    testimony = state.testimony
    if testimony is None or subject_id not in testimony.accused:
        return False
    return await entry_witness(state, queries=queries, conn=conn) is not None


async def entry_witness(state: CombatState, *, queries: Any, conn: Connection | None = None) -> str | None:
    testimony = state.testimony
    if testimony is None:
        return None
    instant = require_entry_instant(state.testimony_entry_instant, state.combat_id)
    if await witness_present_at(testimony.witness, state.location_id, instant, queries=queries, conn=conn):
        return testimony.witness
    return None
