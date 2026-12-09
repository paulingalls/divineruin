"""Check seeded agent catalogs against the runtime parser contracts."""

from collections.abc import Callable
from pathlib import Path

from _gods_content import admit_gods, parse_engine_implementations
from action_sound_content import SoundCatalogError, parse_sound_catalogs
from role_archetypes import validate_role_pool_binding
from unbound_autonomy import parse_unbound
from weapon_proficiency import parse_weapon_proficiencies


def check_catalog_parsers(rows: dict, indexes: dict, root: Path, report: Callable[[str, str, str, str], None]) -> None:
    archetypes = indexes["archetypes"] or {}
    for identity, archetype in archetypes.items():
        try:
            parse_weapon_proficiencies(identity, archetype["weapon_proficiencies"])
        except ValueError as error:
            report("archetypes", identity, "/weapon_proficiencies", str(error))

    for identity, role in (indexes["role_archetypes"] or {}).items():
        try:
            validate_role_pool_binding(identity, role["inventory_pool"], indexes["inventory_pools"] or {})
        except ValueError as error:
            report("role_archetypes", identity, "/inventory_pool", str(error))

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
        admit_gods(rows.get("gods.json"), frozenset(archetypes), registry)
    except ValueError as error:
        report("gods", "<file>", "data", str(error))
