"""Catalog membership and write policies shared by seeding and release planning."""

from pathlib import Path
from typing import Any

from content_world_rows import WORLD_SCHEMAS

UNSEEDED = frozenset({"audio_manifest.json"})
TABLE_MAP = {
    filename: filename.removesuffix(".json")
    for filename, binding in sorted(
        WORLD_SCHEMAS.items(), key=lambda entry: entry[1][2] if len(entry[1]) == 3 else len(WORLD_SCHEMAS)
    )
    if filename not in UNSEEDED
}
OBJECT_CATALOGS = frozenset(filename for filename in TABLE_MAP if WORLD_SCHEMAS[filename][1] is None)
EMPTY_OBJECT_CATALOGS = frozenset({"scene_encounters.json"})
PK_COLUMN = {
    table: identity
    for filename, table in TABLE_MAP.items()
    if (identity := WORLD_SCHEMAS[filename][1]) not in (None, "id")
}

MUTABLE_SEED_TABLES = frozenset({"players", "npc_state", "player_map_progress"})
GATHERING_STATE_KEYS = ("quantity", "discovered")

OBSOLETE_SEED_IDS = {"inventory_pools": ("market_general", "grimjaw_weapons", "millhaven_supplies")}
REPLACE_SEED_TABLES = frozenset({"action_sounds", "combat_sounds", "regions", "cultures", "voice_registry"})


def catalog_is_skipped(table: str, *, catalog_only: bool = False) -> bool:
    return table == "players" or (catalog_only and table in MUTABLE_SEED_TABLES)


def catalog_replaces(table: str, *, authored: bool) -> bool:
    return authored and table in REPLACE_SEED_TABLES


def catalog_insert_only(table: str, production: bool) -> bool:
    return production and table == "npc_state"


def catalog_update_data(table: str, production: bool, stored: str, incoming: str) -> str:
    if production and table == "gathering_nodes":
        state = ", ".join(f"'{key}', {stored}->'{key}'" for key in GATHERING_STATE_KEYS)
        return f"{incoming} || jsonb_build_object({state})"
    return incoming


class InvalidContent(Exception):
    pass


def catalog_rows(snapshot: dict[str, Any], filename: str, table: str) -> list[tuple[str, dict]]:
    entities = snapshot.get(filename)
    if filename in OBJECT_CATALOGS:
        if not isinstance(entities, dict):
            raise InvalidContent(f"{filename}: expected an object catalog")
        if not entities and filename not in EMPTY_OBJECT_CATALOGS:
            raise InvalidContent(f"{filename}: expected a nonempty object catalog")
        return [(Path(filename).stem, entities)]
    if filename not in snapshot:
        return []
    if not isinstance(entities, list):
        raise InvalidContent(f"{filename}: expected an array of entities")
    pk = PK_COLUMN.get(table, "id")
    rows = []
    for i, row in enumerate(entities):
        value = row.get(pk) if isinstance(row, dict) else None
        if not isinstance(value, str) or not value.strip():
            raise InvalidContent(f"{filename} row {i} has no {pk!r}")
        rows.append((value, row))
    return rows
