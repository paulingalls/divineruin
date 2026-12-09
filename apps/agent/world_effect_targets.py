"""Resolve authored NPC aliases without depending on gameplay or storage."""

from collections.abc import Collection, Mapping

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
