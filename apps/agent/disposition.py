"""Disposition resolution and event payloads."""

from datetime import datetime, timedelta
from enum import Enum
from types import ModuleType
from typing import TYPE_CHECKING

from livekit.agents.llm import ToolError

import db_content_queries
from role_archetypes import DISPOSITION_INDEX, DISPOSITIONS

if TYPE_CHECKING:
    from combat_state import CombatState
    from session_data import CompanionState


class NpcLookup(Enum):
    UNLOADED = "unloaded"


def _default_disposition(npc: dict | None) -> str:
    return npc.get("default_disposition", "neutral") if npc is not None else "neutral"


def effective_disposition(stored: str, npc: dict | None, elapsed: timedelta, real_day: timedelta) -> str:
    """Move a stored standing toward the NPC's default by elapsed whole intervals."""
    if npc is None or npc.get("reinvitation", {}).get("action", {}).get("option") == "invite":
        return stored
    start = DISPOSITION_INDEX.get(stored)
    target = DISPOSITION_INDEX.get(_default_disposition(npc))
    if start is None or target is None:
        return stored
    interval = real_day * (7 if npc.get("tier") == 2 else 14)
    steps = max(0, elapsed // interval)
    if start < target:
        return DISPOSITIONS[min(start + steps, target)]
    return DISPOSITIONS[max(start - steps, target)]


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
    instant: datetime | None = None,
    relationship_queries_mod=None,
    content_mod=db_content_queries,
) -> str:
    """Read a player's standing. Pass the loaded NPC row when available."""
    if relationship_queries_mod is None:
        import db_relationship_queries as relationship_queries_mod

    loaded_npc: dict | None = await content_mod.get_npc(npc_id) if isinstance(npc, NpcLookup) else npc
    disposition = await relationship_queries_mod.get_npc_disposition(
        npc_id, player_id, conn=conn, for_update=for_update, npc=loaded_npc, instant=instant
    )
    return _default_disposition(loaded_npc) if disposition is None else disposition


async def resolve_dispositions(
    npcs: list[dict], player_id: str, instant: datetime, *, relationship_queries_mod=None
) -> dict[str, str]:
    if not npcs:
        return {}
    if relationship_queries_mod is None:
        import db_relationship_queries as relationship_queries_mod

    overrides = await relationship_queries_mod.get_npc_dispositions(
        {npc["id"]: npc for npc in npcs}, player_id, instant
    )
    return {npc["id"]: overrides.get(npc["id"], _default_disposition(npc)) for npc in npcs}
