"""Check seeded agent catalogs against the runtime parser contracts."""

from collections.abc import Callable
from pathlib import Path
from typing import get_args

from content_audio import media_references
from world_content_references import RequiredRow, admit_reference

import ability_registry
import spells
from _gods_content import admit_gods
from abilities import parse_ability_row
from ability_variants import parse_ability_variant_row
from action_sound_content import SoundCatalogError, parse_sound_catalogs
from aethos_clock import Season
from archetypes import parse_archetype_row
from companion_profiles import parse_companion_row
from economy_pricing import parse_economy_pricing
from encounter_family_content import CreatureRules, admit_family_content
from encounter_references import encounter_reference_errors
from encounter_scene import validate_scene
from hollowed_hallucinations import parse_hollowed_hallucination_row
from inventory_pools import bound_inventory_pools, parse_inventory_pools
from item_effects import parse_item_row
from market_event_rows import market_row_errors
from materials import parse_material_row
from milestones import parse_milestone_row
from quality_outcomes import parse_quality_outcome_row
from racial_resonance import parse_racial_resonance_row
from recipes import parse_recipe_row
from role_archetypes import parse_role_archetype_row, validate_role_pool_binding
from settlement_templates import parse_settlement_template_row
from training_rules import parse_activity_type_row
from world_schema import ContentSchemaError

PYTHON_CATALOGS = {
    "items": parse_item_row,
    "recipes": parse_recipe_row,
    "quality_outcomes": parse_quality_outcome_row,
    "materials_catalog": parse_material_row,
    "archetypes": parse_archetype_row,
    "racial_resonance_bonuses": parse_racial_resonance_row,
    "archetype_abilities": parse_ability_row,
    "archetype_milestones": parse_milestone_row,
    "mentor_variants": parse_ability_variant_row,
    "role_archetypes": parse_role_archetype_row,
    "settlement_templates": parse_settlement_template_row,
    "companions": parse_companion_row,
    "training_activity_types": parse_activity_type_row,
    "hollowed_hallucinations": parse_hollowed_hallucination_row,
}


def check_catalog_parsers(rows: dict, indexes: dict, root: Path, report: Callable[[str, str, str, str], None]) -> None:
    archetypes = indexes["archetypes"] or {}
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
    parsed_spells = None
    registrations = None
    if manifest := indexes["ability_modules"]:
        try:
            registrations = ability_registry.admit_ability_modules(manifest["ability_modules"])
        except ContentSchemaError as error:
            report("ability_modules", "ability_modules", "/", str(error))
    if registrations is not None and (spell_rows := indexes["spells"]):
        ability_registry.install(registrations)
        try:
            parsed_spells = spells.parse_spell_catalog(
                ({"id": identity, "data": row} for identity, row in spell_rows.items()),
                (
                    {"id": identity, "category": row.get("category")}
                    for identity, row in (indexes["creatures"] or {}).items()
                ),
            )
        except ValueError as error:
            report("spells", "<file>", "data", str(error))
    if parsed_spells is not None:
        spells.set_spells(parsed_spells)
    for kind, parser in PYTHON_CATALOGS.items():
        for identity, row in (indexes[kind] or {}).items():
            if kind == "archetype_abilities" and row.get("spell_id") and parsed_spells is None:
                continue
            try:
                parser(identity, row)
            except ValueError as error:
                if kind == "archetypes" and isinstance(error, ContentSchemaError):
                    field, _, message = str(error).removeprefix(f"archetypes.json: {identity}: ").partition(": ")
                    report(kind, identity, field, message)
                else:
                    field = "/weapon_proficiencies" if kind == "archetypes" else "/"
                    report(kind, identity, field, str(error))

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


def catalog_references(
    indexes: dict,
    report: Callable[[str, str, str, str], None],
    requirements: list[RequiredRow] | None = None,
) -> tuple[frozenset[str], dict[str, CreatureRules]]:
    media_references(indexes, report)
    check_weather_references(indexes, report)
    check_corruption_thresholds(indexes, report)
    owners: dict[str, str] = {}
    rules: dict[str, CreatureRules] = {}
    if (families := indexes.get("encounter_families")) and (creatures := indexes.get("creatures")) is not None:
        rules, owners, _ = admit_family_content(
            families["encounter_families"],
            creatures,
            indexes.get("encounter_templates") or {},
            report=lambda error: report("encounter_families", "encounter_families", "/", str(error)),
        )

    def reference(kind: str, identity: str, field: str, target: str, value: str) -> None:
        admit_reference(
            indexes,
            report,
            kind,
            identity,
            field,
            value,
            target,
            f"{target} reference",
            requirements=requirements,
        )

    events = indexes["events"] or {}
    for identity, event in events.items():
        if event["type"] != "economic":
            continue
        market = event["market"]
        for index, region in enumerate(market["regions"]):
            reference("events", identity, f"/market/regions/{index}", "regions", region)
        if "during" in market:
            reference("events", identity, "/market/during", "events", market["during"])
    for identity, field, message in market_row_errors(events):
        report("events", identity, field, message)

    for identity, row in (indexes["recipes"] or {}).items():
        reference("recipes", identity, "/output_item", "items", row["output_item"])
        reference("recipes", identity, "/crafting_npc_id", "npcs", row["crafting_npc_id"])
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
        reference("training_programs", identity, "/mentor_id", "npcs", row["mentor_id"])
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

    return frozenset(owners.values()), rules


def check_weather_references(indexes: dict, report: Callable[[str, str, str, str], None]) -> None:
    season_names = set(get_args(Season))
    for identity, row in (indexes["regions"] or {}).items():
        if "weather" not in row:
            continue
        weather = row["weather"]
        seen = set()
        for index, kind in enumerate(weather["kinds"]):
            kind_id = kind["id"]
            if kind_id in seen:
                report(
                    "regions",
                    identity,
                    f"/weather/kinds/{index}/id",
                    f"duplicate kind {kind_id!r}",
                )
            seen.add(kind_id)
        seasons = weather["seasons"]
        for name in sorted(season_names - seasons.keys()):
            report("regions", identity, f"/weather/seasons/{name}", "missing season")
        for name in sorted(seasons.keys() - season_names):
            report("regions", identity, f"/weather/seasons/{name}", "unknown season")
        for name, pattern in seasons.items():
            weights = pattern["weights"]
            path = f"/weather/seasons/{name}/weights"
            for kind_id in sorted(weights.keys() - seen):
                report("regions", identity, f"{path}/{kind_id}", "unknown kind")
            if sum(weights.values()) == 0:
                report("regions", identity, path, "expected positive total weight")
    for identity, row in (indexes["locations"] or {}).items():
        if row.get("open_sky") and row["terrain"] == "underground":
            report(
                "locations",
                identity,
                "/open_sky",
                "underground terrain cannot be open to the sky",
            )


def check_corruption_thresholds(indexes: dict, report: Callable[[str, str, str, str], None]) -> None:
    for identity, row in (indexes["regions"] or {}).items():
        if "corruption" not in row:
            continue
        seen = set()
        for index, threshold in enumerate(row["corruption"]["thresholds"]):
            level = threshold["level"]
            if level in seen:
                report(
                    "regions",
                    identity,
                    f"/corruption/thresholds/{index}/level",
                    f"duplicate level {level}",
                )
            seen.add(level)


def check_encounter_templates(
    indexes: dict,
    named_owner_ids: frozenset[str],
    report: Callable[[str, str, str, str], None],
) -> None:
    name = "encounter_templates"
    for identity, row in (indexes[name] or {}).items():
        errors = encounter_reference_errors(
            row,
            indexes["creatures"],
            named_owner_ids=named_owner_ids,
            npc_ids=indexes["npcs"],
        )
        for field, error in errors:
            report(name, identity, field, error)
        if any(field == "definition" for field, _ in errors):
            continue
        try:
            validate_scene(row)
        except ValueError as error:
            report(name, identity, "scene", str(error))


def check_economy_catalogs(indexes: dict, report: Callable[[str, str, str, str], None]) -> None:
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
