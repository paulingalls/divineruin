"""Install ability registrations from the seeded pack."""

import ability_registry
import db

CATALOG_TABLE = "ability_modules"
is_loaded = ability_registry.is_loaded


async def load_ability_modules() -> None:
    rows = await db.fetch_catalog("SELECT id, data FROM ability_modules")
    ability_registry.install(ability_registry.admit_ability_modules(rows[CATALOG_TABLE]))
