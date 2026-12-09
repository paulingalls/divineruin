"""Check seeded agent catalogs against the runtime parser contracts."""

from collections.abc import Callable
from pathlib import Path

from _gods_content import admit_gods, parse_engine_implementations
from action_sound_content import SoundCatalogError, parse_sound_catalogs
from unbound_autonomy import parse_unbound


def check_catalog_parsers(rows: dict, root: Path, report: Callable[[str, str, str, str], None]) -> None:
    try:
        parse_sound_catalogs(rows.get("combat_sounds.json"), rows.get("action_sounds.json"), root)
    except SoundCatalogError as error:
        report(error.catalog, "<file>", "data", str(error))
    try:
        parse_unbound(rows.get("unbound.json"))
    except ValueError as error:
        report("unbound", "<file>", "data", str(error))

    try:
        registry = parse_engine_implementations(rows.get("engine_implementations.json"))
    except ValueError as error:
        report("engine_implementations", "<file>", "data", str(error))
        return
    try:
        archetypes = rows.get("archetypes.json")
        if not isinstance(archetypes, list) or any(
            not isinstance(row, dict) or not isinstance(row.get("id"), str) for row in archetypes
        ):
            raise ValueError("archetypes.json: expected archetype rows with string IDs")
        admit_gods(rows.get("gods.json"), frozenset(row["id"] for row in archetypes), registry)
    except ValueError as error:
        report("gods", "<file>", "data", str(error))
