"""Install encounter lifecycle hooks from the seeded pack at startup."""

import db
import encounter_registry
from encounter_family_content import parse_encounter_families, unknown_families
from world_schema import ContentSchemaError

CATALOG_TABLE = "encounter_families"


def is_loaded() -> bool:
    return encounter_registry.is_loaded()


async def load_encounter_families() -> None:
    rows = await db.fetch_catalog("SELECT id, data FROM encounter_families")
    mapping = parse_encounter_families(rows[CATALOG_TABLE])
    families = encounter_registry.read_registrations(mapping)
    creatures = await db.fetch_catalog("SELECT id, data FROM creatures")

    for creature, diagnostic in unknown_families(creatures, families):
        raise ContentSchemaError(f"creatures.json: {creature}: /encounter_family: {diagnostic}")
    for creature, row in creatures.items():
        if (selector := row.get("encounter_family")) is not None and families[selector].owner_id != creature:
            owner = families[selector].owner_id
            raise ContentSchemaError(
                f"creatures.json: {creature}: /encounter_family: {selector!r} belongs to {owner!r}"
            )
    for key, family in families.items():
        if (row := creatures.get(family.owner_id)) is not None and row.get("encounter_family") != key:
            raise ContentSchemaError(
                f"creatures.json: {family.owner_id}: /encounter_family: expected {key!r}, "
                f"got {row.get('encounter_family')!r}"
            )
    encounter_registry.install(families)
