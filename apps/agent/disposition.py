"""Disposition resolution and event payloads."""

from enum import Enum
from types import ModuleType
from typing import TYPE_CHECKING

from livekit.agents.llm import ToolError

import db_content_queries
import db_relationship_queries

if TYPE_CHECKING:
    from combat_state import CombatState
    from session_data import CompanionState


class NpcLookup(Enum):
    UNLOADED = "unloaded"


def _default_disposition(npc: dict | None) -> str:
    return npc.get("default_disposition", "neutral") if npc is not None else "neutral"


def build_disposition_changed_payload(
    npc_id: str, npc_name: str, previous: str, new: str, reason: str
) -> dict[str, str]:
    return {"npc_id": npc_id, "npc_name": npc_name, "previous": previous, "new": new, "reason": reason}


async def resolve_disposition_target(
    npc_id: str,
    companion: "CompanionState | None",
    *,
    content_mod: ModuleType,
    combat_state: "CombatState | None" = None,
) -> tuple[str, dict | None]:
    npc = await content_mod.get_npc(npc_id)
    if npc is not None:
        return npc["name"], npc
    if companion is not None and companion.id == npc_id:
        return companion.name, None
    # A creature combatant is an instance with no npcs row.
    participant = combat_state.get_participant(npc_id) if combat_state is not None else None
    if participant is not None:
        return participant.name, None
    raise ToolError(f"Unknown NPC '{npc_id}'.")


async def resolve_disposition(
    npc_id: str,
    player_id: str,
    *,
    conn=None,
    for_update: bool = False,
    npc: dict | NpcLookup | None = NpcLookup.UNLOADED,
    relationship_queries_mod=db_relationship_queries,
    content_mod=db_content_queries,
) -> str:
    """Read a player's standing. Pass the loaded NPC row when available."""
    disposition = await relationship_queries_mod.get_npc_disposition(
        npc_id, player_id, conn=conn, for_update=for_update
    )
    if disposition is not None:
        return disposition
    loaded_npc: dict | None = await content_mod.get_npc(npc_id) if isinstance(npc, NpcLookup) else npc
    return _default_disposition(loaded_npc)


async def resolve_dispositions(
    npcs: list[dict], player_id: str, *, relationship_queries_mod=db_relationship_queries
) -> dict[str, str]:
    if not npcs:
        return {}
    overrides = await relationship_queries_mod.get_npc_dispositions([npc["id"] for npc in npcs], player_id)
    return {npc["id"]: overrides.get(npc["id"]) or _default_disposition(npc) for npc in npcs}
