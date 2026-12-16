"""Install encounter lifecycle hooks from the seeded pack at startup."""

import db
import encounter_registry
from encounter_family_content import (
    parse_encounter_families,
    read_creature_rules,
    resolve_family_owners,
    resolve_family_templates,
    validate_executed_actions,
)
from world_schema import ContentSchemaError

CATALOG_TABLE = "encounter_families"


def is_loaded() -> bool:
    return encounter_registry.is_loaded()


def admit_encounter_families(
    mapping_row: object, creatures: dict[str, dict], templates: dict[str, dict]
) -> dict[str, encounter_registry.EncounterFamily]:
    mapping = parse_encounter_families(mapping_row)
    rules = read_creature_rules(mapping)
    owners = resolve_family_owners(mapping, creatures)
    validate_executed_actions(rules, owners, creatures)
    bindings = resolve_family_templates(owners, templates)
    try:
        return encounter_registry.read_registrations(mapping, owners, bindings, rules)
    except ValueError as exc:
        raise ContentSchemaError(f"encounter_families.json: {exc}") from exc


async def load_encounter_families() -> None:
    rows = await db.fetch_catalog("SELECT id, data FROM encounter_families")
    creatures = await db.fetch_catalog("SELECT id, data FROM creatures")
    templates = await db.fetch_catalog("SELECT id, data FROM encounter_templates")
    encounter_registry.install(admit_encounter_families(rows[CATALOG_TABLE], creatures, templates))
