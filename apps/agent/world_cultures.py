"""Character starting locations loaded from authored culture rows."""

from world_row_catalog import WorldRowCatalog

catalog = WorldRowCatalog("culture", "cultures")
load_cultures = catalog.load
is_loaded = catalog.is_loaded


def get_starting_location(culture_id: str) -> str:
    return catalog.require(culture_id)["starting_location"]
