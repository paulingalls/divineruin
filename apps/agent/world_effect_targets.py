"""Resolve authored NPC aliases without depending on gameplay or storage."""

from collections.abc import Collection, Mapping

from world_flags import flag_key

COMPANION_SHORTHAND = "companion"


def disposition_aliases(npcs: Mapping[str, dict], companion_ids: Collection[str]) -> dict[str, str]:
    aliases: dict[str, str] = {}
    for npc_id, npc in npcs.items():
        if "effect_shorthand" not in npc:
            continue
        alias = npc["effect_shorthand"]
        if alias == COMPANION_SHORTHAND:
            raise ValueError(f"{npc_id}: effect_shorthand {alias!r} is reserved")
        if alias in aliases:
            raise ValueError(f"{npc_id}: duplicate effect_shorthand {alias!r} on {aliases[alias]!r}")
        if alias in companion_ids or (alias in npcs and alias != npc_id):
            raise ValueError(f"{npc_id}: effect_shorthand {alias!r} collides with a direct target id")
        aliases[alias] = npc_id
    return aliases


def unlock_flag(location: Mapping[str, object]) -> str:
    """Find the one world flag that can open this location on its own."""
    requirement = location.get("requires")
    flags = []
    if isinstance(requirement, dict):
        leaves = requirement.get("any", [requirement])
        flags = [leaf["world_flag"] for leaf in leaves if "world_flag" in leaf]
    if len(flags) != 1:
        raise ValueError(f"location {location['id']!r} needs exactly one direct world_flag to unlock")
    return flag_key(flags[0])
