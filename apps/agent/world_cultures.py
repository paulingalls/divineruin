"""Culture affinities and starting locations loaded from authored culture rows."""

from world_row_catalog import WorldRowCatalog

catalog = WorldRowCatalog("culture", "cultures")
load_cultures = catalog.load
is_loaded = catalog.is_loaded


def culture_name(culture_id: str) -> str:
    return culture_id.replace("_", " ").title()


def get_starting_location(culture_id: str) -> str:
    return catalog.require(culture_id)["starting_location"]


def culture_affinities() -> list[tuple[str, dict]]:
    return sorted(
        ((identity, catalog.require(identity)) for identity in catalog.ids()),
        key=lambda entry: (entry[1]["tie_order"], entry[0]),
    )
