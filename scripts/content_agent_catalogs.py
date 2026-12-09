"""Check seeded agent catalogs against the runtime parser contracts."""

from collections.abc import Callable
from pathlib import Path

from _gods_content import admit_gods
from action_sound_content import SoundCatalogError, parse_sound_catalogs
from role_archetypes import validate_role_pool_binding
from spells import parse_spell_catalog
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
    if spells := indexes["spells"]:
        try:
            parse_spell_catalog(
                ({"id": identity, "data": row} for identity, row in spells.items()),
                (
                    {"id": identity, "category": row.get("category")}
                    for identity, row in (indexes["creatures"] or {}).items()
                ),
            )
        except ValueError as error:
            report("spells", "<file>", "data", str(error))

    gods = indexes["gods"]
    engine = indexes["engine_implementations"]
    if (
        gods
        and len(gods) == len(rows["gods.json"])
        and engine
        and archetypes
        and len(archetypes) == len(rows["archetypes.json"])
    ):
        try:
            admit_gods(
                list(gods.values()),
                frozenset(archetypes),
                engine["engine_implementations"],
            )
        except ValueError as error:
            report("gods", "<file>", "data", str(error))
