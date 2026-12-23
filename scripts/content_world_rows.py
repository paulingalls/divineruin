"""Admit authored world corpora before traversing their references."""

from typing import Any

WORLD_CATALOGS = (
    "locations",
    "npcs",
    "scenes",
    "quests",
    "items",
    "encounter_templates",
    "creatures",
    "companions",
    "factions",
    "loot_tables",
    "gathering_nodes",
    "materials_catalog",
)

EMPTY_ROW_CATALOGS = frozenset({"location_art"})

WORLD_SCHEMAS: dict[str, tuple[str, str | None]] = {
    "prompt_world.json": ("prompt_world.schema.json", None),
    "creatures.json": ("creatures.schema.json", "id"),
    "loot_tables.json": ("loot_tables.schema.json", "id"),
    "combat_sounds.json": ("combat_sounds.schema.json", "id"),
    "action_sounds.json": ("action_sounds.schema.json", "id"),
    "items.json": ("items.schema.json", "id"),
    "recipes.json": ("recipes.schema.json", "id"),
    "quality_outcomes.json": ("quality_outcomes.schema.json", "id"),
    "materials_catalog.json": ("materials_catalog.schema.json", "id"),
    "inventory_pools.json": ("inventory_pools.schema.json", "id"),
    "pricing.json": ("pricing.schema.json", "id"),
    "settlement_templates.json": ("settlement_templates.schema.json", "id"),
    "training_activity_types.json": ("training_activity_types.schema.json", "id"),
    "training_programs.json": ("training_programs.schema.json", "id"),
    "errand_templates.json": ("errand_templates.schema.json", "id"),
    "creation_offer.json": ("creation_offer.schema.json", None),
    "world_clock.json": ("world_clock.schema.json", None),
    "regions.json": ("region.schema.json", "id"),
    "cultures.json": ("culture.schema.json", "id"),
    "locations.json": ("location.schema.json", "id"),
    "npcs.json": ("npc.schema.json", "id"),
    "npc_state.json": ("npc_state.schema.json", "npc_id"),
    "voice_registry.json": ("voice_registry.schema.json", "character_id"),
    "quests.json": ("quest.schema.json", "id"),
    "scenes.json": ("scene.schema.json", "id"),
    "events.json": ("event.schema.json", "id"),
    "lore_entries.json": ("lore_entry.schema.json", "id"),
    "factions.json": ("faction.schema.json", "id"),
    "encounter_templates.json": ("encounter_template.schema.json", "id"),
    "gathering_nodes.json": ("gathering_node.schema.json", "id"),
    "archetypes.json": ("archetypes.schema.json", "id"),
    "archetype_abilities.json": ("archetype_abilities.schema.json", "id"),
    "archetype_milestones.json": ("archetype_milestones.schema.json", "id"),
    "mentor_variants.json": ("mentor_variants.schema.json", "id"),
    "role_archetypes.json": ("role_archetypes.schema.json", "id"),
    "companions.json": ("companions.schema.json", "id"),
    "level_progression.json": ("level_progression.schema.json", "id"),
    "players.json": ("players.schema.json", "player_id"),
    "spells.json": ("spells.schema.json", "id"),
    "gods.json": ("gods.schema.json", "god_id"),
    "ability_modules.json": ("ability_modules.schema.json", None),
    "scene_encounters.json": ("scene_encounters.schema.json", None),
    "encounter_families.json": ("encounter_families.schema.json", None),
    "engine_implementations.json": ("engine_implementations.schema.json", None),
    "unbound.json": ("unbound.schema.json", None),
    "racial_resonance_bonuses.json": ("racial_resonance_bonuses.schema.json", "id"),
    "hollowed_hallucinations.json": ("hollowed_hallucinations.schema.json", "id"),
    "audio_manifest.json": ("audio_manifest.schema.json", "id"),
    "location_art.json": ("location_art.schema.json", "id"),
}


def world_indexes(snapshot: dict[str, Any], errors: list[str]) -> dict[str, dict[str, dict] | None]:
    from world_schema import schema_row_errors, schema_validator

    indexes: dict[str, dict[str, dict] | None] = {}
    for filename, (schema, identity) in WORLD_SCHEMAS.items():
        validator = schema_validator(schema)
        catalog = filename.removesuffix(".json")
        rows = snapshot.get(filename)
        if filename not in snapshot:
            errors.append(f"{filename}: missing bound pack file")
            indexes[catalog] = None
            continue
        if identity is None:
            problems = schema_row_errors(validator, rows)
            errors.extend(f"{filename}: {catalog}: {problem}" for problem in problems)
            indexes[catalog] = None if problems else {catalog: rows}
            continue
        if not isinstance(rows, list) or (not rows and catalog not in EMPTY_ROW_CATALOGS):
            expected = "an array" if catalog in EMPTY_ROW_CATALOGS else "nonempty world corpus"
            errors.append(f"{filename}: <file>: /: expected {expected}")
            indexes[catalog] = None
            continue
        index: dict[str, dict] = {}
        seen: set[str] = set()
        for number, row in enumerate(rows):
            value = row.get(identity) if isinstance(row, dict) else None
            entity = value if isinstance(value, str) and value.strip() else f"<row {number}>"
            problems = schema_row_errors(validator, row)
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
