"""Seed and runtime admission for the encounter family selector."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from importlib import import_module
from typing import TYPE_CHECKING, cast

from condition_catalog import CONDITION_CATALOG
from encounter_places import FamilyPlaces
from world_schema import ContentSchemaError, validate_world_row

if TYPE_CHECKING:
    from action_contracts import ActionContract

CREATURE_ACTION_GROUPS = ("attacks", "actives", "passives", "reactions")


@dataclass(frozen=True)
class CreatureRules:
    condition_immunities: tuple[tuple[str, str], ...] = ()
    executed_action_names: tuple[str, ...] = ()
    executed_action_kinds: tuple[str, ...] = ()
    executes_resolution: bool = False
    deferred_kind_descriptions: tuple[tuple[str, str], ...] = ()
    all_effects_executed: bool = False
    hollow_metadata_executed: bool = False
    durationless_conditions: tuple[tuple[str, str], ...] = ()
    legendary_bindings: tuple[tuple[str, str], ...] = ()
    action_contract: ActionContract | None = None


def read_creature_rules(mapping: Mapping[str, str]) -> dict[str, CreatureRules]:
    rules = {}
    for family, module in mapping.items():
        provider = import_module(module)
        label = f"encounter family {family!r} module {module!r}: CREATURE_RULES"
        try:
            value = provider.CREATURE_RULES
        except AttributeError as error:
            raise ContentSchemaError(f"{label}: required export is missing") from error
        if not isinstance(value, CreatureRules):
            raise ContentSchemaError(f"{label}: expected CreatureRules")
        _validate_immunities(value.condition_immunities, f"{label}.condition_immunities")
        rules[family] = value
    return rules


def _validate_immunities(immunities: object, label: str) -> None:
    if not isinstance(immunities, tuple):
        raise ContentSchemaError(f"{label}: expected tuple")
    seen: set[str] = set()
    for pair in immunities:
        if not isinstance(pair, tuple) or len(pair) != 2:
            raise ContentSchemaError(f"{label}: expected (condition, source) pair")
        condition, source = pair
        if not isinstance(condition, str) or condition not in CONDITION_CATALOG:
            raise ContentSchemaError(f"{label}: unknown condition {condition!r}")
        if not isinstance(source, str) or not source.strip():
            raise ContentSchemaError(f"{label}: expected nonblank source for {condition!r}")
        if condition in seen:
            raise ContentSchemaError(f"{label}: duplicate condition {condition!r}")
        seen.add(condition)


def parse_encounter_families(row: object) -> dict[str, str]:
    validate_world_row("encounter_families", "encounter_families.json", "encounter_families", row)
    return cast(dict[str, str], row)


def resolve_family_owners(mapping: Mapping[str, str], creatures: Mapping[str, dict]) -> dict[str, str]:
    candidates: dict[str, list[str]] = {key: [] for key in mapping}
    for creature_id, row in creatures.items():
        if "encounter_family" not in row:
            continue
        family = row["encounter_family"]
        if not isinstance(family, str) or family not in candidates:
            raise ContentSchemaError(
                f"creatures.json: {creature_id}: /encounter_family: unknown encounter_families reference {family!r}"
            )
        candidates[family].append(creature_id)
    owners = {}
    for family, ids in candidates.items():
        if len(ids) != 1:
            raise ContentSchemaError(f"encounter family {family!r} requires one owner, found {sorted(ids)!r}")
        owners[family] = ids[0]
    return owners


def validate_executed_actions(
    rules: Mapping[str, CreatureRules], owners: Mapping[str, str], creatures: Mapping[str, dict]
) -> None:
    for family, owner in owners.items():
        creature = creatures[owner]
        authored = {action["name"] for group in CREATURE_ACTION_GROUPS for action in creature[group]}
        for name in rules[family].executed_action_names:
            if name not in authored:
                raise ContentSchemaError(
                    f"encounter family {family!r} owner {owner!r}: executed action {name!r} is not authored"
                )


def resolve_family_templates(owners: Mapping[str, str], templates: Mapping[str, dict]) -> dict[str, tuple[str, ...]]:
    families = {owner: family for family, owner in owners.items()}
    bindings: dict[str, set[str]] = {key: set() for key in owners}
    for template_id, row in templates.items():
        for enemy in row["enemies"]:
            if (family := families.get(enemy["creature_id"])) is not None:
                bindings[family].add(template_id)
    for family, ids in bindings.items():
        if len(ids) > 1:
            raise ContentSchemaError(f"encounter family {family!r} has multiple templates: {sorted(ids)!r}")
    return {key: tuple(ids) for key, ids in bindings.items()}


def admit_family_content(
    mapping: Mapping[str, str],
    creatures: Mapping[str, dict],
    templates: Mapping[str, dict],
    *,
    report: Callable[[ContentSchemaError], None] | None = None,
) -> tuple[dict[str, CreatureRules], dict[str, str], dict[str, tuple[str, ...]]]:
    rules: dict[str, CreatureRules] = {}
    owners: dict[str, str] = {}
    bindings: dict[str, tuple[str, ...]] = {}
    try:
        rules = read_creature_rules(mapping)
        owners = resolve_family_owners(mapping, creatures)
        validate_executed_actions(rules, owners, creatures)
        bindings = resolve_family_templates(owners, templates)
        for key, module in mapping.items():
            label = f"encounter family {key!r} module {module!r}: PLACES"
            places = getattr(import_module(module), "PLACES", None)
            if not isinstance(places, FamilyPlaces):
                raise ContentSchemaError(f"{label}: expected FamilyPlaces")
            places.validate(label)
    except ContentSchemaError as error:
        if report is None:
            raise
        # The checker keeps the facts already admitted to diagnose the rest of the pack.
        report(error)
    return rules, owners, bindings
