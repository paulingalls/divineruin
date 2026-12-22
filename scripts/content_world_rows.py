"""Admit authored world corpora before traversing their references."""

from typing import Any

# Seed positions preserve operator output order independently of validation order.
WORLD_SCHEMAS: dict[str, tuple[str, str | None] | tuple[str, str | None, int]] = {
    "prompt_world.json": ("prompt_world.schema.json", None, 0),
    "creatures.json": ("creatures.schema.json", "id", 46),
    "loot_tables.json": ("loot_tables.schema.json", "id", 18),
    "combat_sounds.json": ("combat_sounds.schema.json", "id", 4),
    "action_sounds.json": ("action_sounds.schema.json", "id", 5),
    "items.json": ("items.schema.json", "id", 10),
    "recipes.json": ("recipes.schema.json", "id", 40),
    "quality_outcomes.json": ("quality_outcomes.schema.json", "id", 42),
    "materials_catalog.json": ("materials_catalog.schema.json", "id", 41),
    "inventory_pools.json": ("inventory_pools.schema.json", "id", 26),
    "pricing.json": ("pricing.schema.json", "id", 44),
    "settlement_templates.json": ("settlement_templates.schema.json", "id", 35),
    "training_activity_types.json": ("training_activity_types.schema.json", "id", 37),
    "training_programs.json": ("training_programs.schema.json", "id", 38),
    "errand_templates.json": ("errand_templates.schema.json", "id", 39),
    "creation_offer.json": ("creation_offer.schema.json", None, 1),
    "world_clock.json": ("world_clock.schema.json", None, 2),
    "regions.json": ("region.schema.json", "id", 6),
    "cultures.json": ("culture.schema.json", "id", 7),
    "locations.json": ("location.schema.json", "id", 8),
    "npcs.json": ("npc.schema.json", "id", 9),
    "npc_state.json": ("npc_state.schema.json", "npc_id", 16),
    "voice_registry.json": ("voice_registry.schema.json", "character_id", 25),
    "quests.json": ("quest.schema.json", "id", 12),
    "scenes.json": ("scene.schema.json", "id", 11),
    "events.json": ("event.schema.json", "id", 19),
    "lore_entries.json": ("lore_entry.schema.json", "id", 14),
    "factions.json": ("faction.schema.json", "id", 13),
    "encounter_templates.json": ("encounter_template.schema.json", "id", 17),
    "gathering_nodes.json": ("gathering_node.schema.json", "id", 45),
    "archetypes.json": ("archetypes.schema.json", "id", 28),
    "archetype_abilities.json": ("archetype_abilities.schema.json", "id", 29),
    "archetype_milestones.json": ("archetype_milestones.schema.json", "id", 30),
    "mentor_variants.json": ("mentor_variants.schema.json", "id", 33),
    "role_archetypes.json": ("role_archetypes.schema.json", "id", 34),
    "companions.json": ("companions.schema.json", "id", 36),
    "level_progression.json": ("level_progression.schema.json", "id", 27),
    "players.json": ("players.schema.json", "player_id", 15),
    "spells.json": ("spells.schema.json", "id", 31),
    "gods.json": ("gods.schema.json", "god_id", 20),
    "ability_modules.json": ("ability_modules.schema.json", None, 21),
    "scene_encounters.json": ("scene_encounters.schema.json", None, 22),
    "encounter_families.json": ("encounter_families.schema.json", None, 23),
    "engine_implementations.json": ("engine_implementations.schema.json", None, 24),
    "unbound.json": ("unbound.schema.json", None, 3),
    "racial_resonance_bonuses.json": ("racial_resonance_bonuses.schema.json", "id", 32),
    "hollowed_hallucinations.json": ("hollowed_hallucinations.schema.json", "id", 43),
    "audio_manifest.json": ("audio_manifest.schema.json", "id"),
}


def world_indexes(snapshot: dict[str, Any], errors: list[str]) -> dict[str, dict[str, dict] | None]:
    from world_schema import schema_row_errors, schema_validator

    indexes: dict[str, dict[str, dict] | None] = {}
    for filename, binding in WORLD_SCHEMAS.items():
        schema, identity = binding[:2]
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
        if not isinstance(rows, list) or not rows:
            errors.append(f"{filename}: <file>: /: expected nonempty world corpus")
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
