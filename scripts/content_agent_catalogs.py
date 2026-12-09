"""Check seeded agent catalogs against the runtime parser contracts."""

from collections.abc import Callable
from pathlib import Path

from _gods_content import admit_gods
from action_sound_content import SoundCatalogError, parse_sound_catalogs
from economy_pricing import parse_economy_pricing
from inventory_pools import bound_inventory_pools, parse_inventory_pools
from role_archetypes import validate_role_pool_binding
from settlement_templates import parse_settlement_template_row
from spells import parse_spell_catalog
from training_rules import parse_activity_type_row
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

    combat, action = indexes["combat_sounds"], indexes["action_sounds"]
    if (
        combat
        and action
        and len(combat) == len(rows["combat_sounds.json"])
        and len(action) == len(rows["action_sounds.json"])
    ):
        try:
            parse_sound_catalogs(combat, action, root)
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


def economy_references(indexes: dict, report: Callable[[str, str, str, str], None]) -> None:
    def reference(kind: str, identity: str, field: str, target: str, value: str) -> None:
        if indexes.get(target) is not None and value not in indexes[target]:
            report(kind, identity, field, f"unknown {target} reference {value!r}")

    for identity, row in (indexes["recipes"] or {}).items():
        reference("recipes", identity, "/output_item", "items", row["output_item"])
        for field in ("materials", "optional_materials"):
            for index, material in enumerate(row[field]):
                reference(
                    "recipes",
                    identity,
                    f"/{field}/{index}/material_id",
                    "materials_catalog",
                    material["material_id"],
                )

    for identity, row in (indexes["training_programs"] or {}).items():
        reference(
            "training_programs",
            identity,
            "/training_activity_type",
            "training_activity_types",
            row["training_activity_type"],
        )

    for identity, row in (indexes["settlement_templates"] or {}).items():
        for field in (
            "role_counts",
            "role_frequency_modifiers",
            "disposition_modifiers",
        ):
            for role in row.get(field, {}):
                reference(
                    "settlement_templates",
                    identity,
                    f"/{field}/{role}",
                    "role_archetypes",
                    role,
                )


def check_economy_catalogs(indexes: dict, report: Callable[[str, str, str, str], None]) -> None:
    economy_references(indexes, report)
    for kind, parser in (
        ("settlement_templates", parse_settlement_template_row),
        ("training_activity_types", parse_activity_type_row),
    ):
        for identity, row in (indexes[kind] or {}).items():
            try:
                parser(identity, row)
            except ValueError as error:
                report(kind, identity, "/", str(error))

    pools, items = indexes["inventory_pools"], indexes["items"]
    if pools and items:

        def rows(kind: str) -> list[dict]:
            return [{"id": identity, "data": row} for identity, row in (indexes[kind] or {}).items()]

        try:
            admitted = parse_inventory_pools(rows("inventory_pools"), rows("items"))
            bound_inventory_pools(rows("npcs"), admitted)
        except ValueError as error:
            report("inventory_pools", "<catalog>", "/", str(error))

    if economy := (indexes["pricing"] or {}).get("economy"):
        try:
            parse_economy_pricing(economy)
            if pools:
                validate_pricing_pool_ids(economy, pools)
        except ValueError as error:
            report("pricing", "economy", "/", str(error))


def validate_pricing_pool_ids(pricing: dict, pools: dict) -> None:
    if pricing["stock_modifiers"]["military"]["quantity_multiplier"].keys() != pools.keys():
        raise ValueError(
            "pricing[economy].stock_modifiers.military.quantity_multiplier must match the inventory pool ids"
        )
