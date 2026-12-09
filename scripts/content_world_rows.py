"""Admit authored world corpora before traversing their references."""

from typing import Any

from world_schema import row_errors

WORLD_SCHEMAS = {
    "regions": ("region", "id"),
    "cultures": ("culture", "id"),
    "locations": ("location", "id"),
    "npcs": ("npc", "id"),
    "npc_state": ("npc_state", "npc_id"),
    "voice_registry": ("voice_registry", "character_id"),
    "quests": ("quest", "id"),
    "scenes": ("scene", "id"),
    "events": ("event", "id"),
    "lore_entries": ("lore_entry", "id"),
    "factions": ("faction", "id"),
    "encounter_templates": ("encounter_template", "id"),
    "gathering_nodes": ("gathering_node", "id"),
    "audio_manifest": ("audio_manifest", "id"),
}


def world_indexes(snapshot: dict[str, Any], errors: list[str]) -> dict[str, dict[str, dict] | None]:
    indexes: dict[str, dict[str, dict] | None] = {}
    for catalog, (kind, identity) in WORLD_SCHEMAS.items():
        filename = f"{catalog}.json"
        rows = snapshot.get(filename)
        if not isinstance(rows, list) or not rows:
            errors.append(f"{filename}: <file>: /: expected nonempty world corpus")
            indexes[catalog] = None
            continue
        index: dict[str, dict] = {}
        seen: set[str] = set()
        for number, row in enumerate(rows):
            value = row.get(identity) if isinstance(row, dict) else None
            entity = value if isinstance(value, str) and value.strip() else f"<row {number}>"
            problems = row_errors(kind, row)
            if isinstance(value, str) and value.strip():
                if value in seen:
                    problems.append(f"/{identity}: duplicate identity at row {number}")
                seen.add(value)
            if problems:
                errors.extend(f"{filename}: {entity}: {problem}" for problem in problems)
            else:
                index[entity] = row
        indexes[catalog] = index or None
    return indexes
