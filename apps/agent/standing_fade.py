"""Calculate elapsed standing for loaded NPCs."""

from datetime import timedelta
from enum import Enum

from role_archetypes import DISPOSITION_INDEX, DISPOSITIONS


class NpcLookup(Enum):
    UNLOADED = "unloaded"


def default_disposition(npc: dict | None) -> str:
    return npc.get("default_disposition", "neutral") if npc is not None else "neutral"


def effective_disposition(stored: str, npc: dict | None, elapsed: timedelta, real_day: timedelta) -> str:
    """Move a stored standing toward the NPC's default by elapsed whole intervals."""
    if npc is None or npc.get("reinvitation", {}).get("action", {}).get("option") == "invite":
        return stored
    start = DISPOSITION_INDEX.get(stored)
    target = DISPOSITION_INDEX.get(default_disposition(npc))
    if start is None or target is None:
        return stored
    interval = real_day * (7 if npc.get("tier") == 2 else 14)
    steps = max(0, elapsed // interval)
    if start < target:
        return DISPOSITIONS[min(start + steps, target)]
    return DISPOSITIONS[max(start - steps, target)]
