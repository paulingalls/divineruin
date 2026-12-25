"""Regional facts loaded from authored rows."""

from collections.abc import Collection

from world_row_catalog import WorldRowCatalog

catalog = WorldRowCatalog("region", "regions")
load_regions = catalog.load
is_loaded = catalog.is_loaded
require_region = catalog.require


def region_ids() -> Collection[str]:
    return catalog.ids()


def gathering_dc(region_id: str) -> int:
    return catalog.require(region_id)["gathering_dc"]
