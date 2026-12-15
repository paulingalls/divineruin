"""Install scene encounters from the seeded pack."""

import db
import scene_encounter_registry

CATALOG_TABLE = "scene_encounters"
is_loaded = scene_encounter_registry.is_loaded


async def load_scene_encounters() -> None:
    rows = await db.fetch_catalog("SELECT id, data FROM scene_encounters")
    scene_encounter_registry.install(scene_encounter_registry.admit_scene_encounters(rows[CATALOG_TABLE]))
