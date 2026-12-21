"""Validation for the bestiary's universal creature stat block."""

import re
from collections.abc import Callable, Collection, Mapping
from typing import cast

from action_contracts import (
    REACTION_KINDS,
    ActionContract,
    executable_kinds,
    family_action_contracts,
    kind_required_fields,
    validate_action_extensions,
    validate_recharge,
)
from combat_damage_affinity import validate_traits
from combat_init_validation import validate_enemy_action_shapes, validate_enemy_resistance_tags
from creature_turn_traits import validate_turn_traits
from encounter_actions import action_kind, action_kinds, validate_encounter_actions
from encounter_family_content import CreatureRules
from terrain import TerrainType
from world_schema import row_errors, schema_enum

CATEGORIES = schema_enum("creatures.schema.json", "properties", "category")
_NO_FAMILY_RULES = CreatureRules()


def normalize_attack_integers(attack: dict) -> dict:
    return {**attack, **{key: int(attack[key]) for key in ("reach", "to_hit", "dc", "escape_dc") if key in attack}}


def validate_creature_stat_block(
    creature: object,
    *,
    loot_ids: Collection[str],
    regions_allowed: Collection[str],
    family_rules: Mapping[str, CreatureRules],
) -> list[str]:
    if problems := row_errors("creatures", creature):
        return problems
    row = cast(dict, creature)
    rules = family_rules.get(row.get("encounter_family", ""), _NO_FAMILY_RULES)
    return _legality(row, loot_ids, regions_allowed, rules, family_action_contracts(family_rules))


def _legality(
    creature: dict,
    loot_ids: Collection[str],
    regions_allowed: Collection[str],
    rules: CreatureRules,
    contracts: tuple[ActionContract, ...],
) -> list[str]:
    problems: list[str] = []
    executable = executable_kinds(contracts)
    known_kinds = action_kinds(contracts)
    required_fields = kind_required_fields(contracts)

    def combat_entry(action: dict, path: str) -> None:
        enemies = [{"id": path, "action_pool": [action]}]
        try:
            if (
                isinstance(action.get("damage"), str)
                and action["damage"] != "0"
                and not re.fullmatch(r"(?:[0-9]+|[1-9][0-9]*d[1-9][0-9]*(?:[+-][0-9]+)?)", str(action["damage"]))
            ):
                raise ValueError(f"{path}.damage: invalid")
            if isinstance(action.get("recharge"), dict):
                validate_recharge(action["recharge"], f"{path}.recharge")
            validate_enemy_action_shapes(enemies, contracts=contracts)
            validate_encounter_actions(enemies, contracts=contracts)
        except ValueError as exc:
            problems.append(str(exc))

    home_region = creature["home_region"]
    if home_region != "multi_region" and home_region not in regions_allowed:
        problems.append("home_region: unknown region")
    for i, region in enumerate(creature["regions"]):
        if region not in regions_allowed:
            problems.append(f"regions[{i}]: unknown region")
    for i, terrain in enumerate(creature["terrains"]):
        if terrain not in TerrainType:
            problems.append(f"terrains[{i}]: unknown terrain")
    for i, attack in enumerate(creature["attacks"]):
        combat_entry(normalize_attack_integers(attack), f"attacks[{i}]")
    if "multiattack_sequence" in creature:
        problems.extend(_sequence_problems(creature))
    for group in ("passives", "actives", "reactions"):
        for i, ability in enumerate(creature[group]):
            path = f"{group}[{i}]"
            before = len(problems)
            if "turn_start_damage" in ability and (
                group != "passives"
                or ability["turn_start_damage"]
                != {"trigger": "grappled_by_source", "damage": "1d6", "damage_type": "necrotic"}
            ):
                problems.append(f"{path}.turn_start_damage: invalid automatic damage")
            kind = ability.get("kind")
            recharge = ability.get("recharge")
            if group == "actives" and "kind" in ability and kind not in known_kinds:
                try:
                    action_kind(ability, contracts=contracts)
                except ValueError as exc:
                    problems.append(str(exc))
                continue
            if (group != "actives" and kind not in REACTION_KINDS) or (
                kind not in executable and not (kind in ("command", "accusation") and isinstance(recharge, dict))
            ):
                if "recharge" not in ability:
                    problems.append(f"{path}.recharge: required")
                elif recharge is not None and not isinstance(recharge, str):
                    problems.append(f"{path}.recharge: expected string")
            if "kind" not in ability and any(k in ability for k in required_fields):
                problems.append(f"{path}.kind: required")
            if group == "reactions" and "kind" in ability:
                try:
                    if kind not in REACTION_KINDS:
                        raise ValueError(f"{path}.kind: invalid")
                    validate_action_extensions(ability, path, contracts=contracts)
                except ValueError as exc:
                    problems.append(str(exc))
            if group == "actives" and kind is not None and len(problems) == before:
                if (
                    kind == "attack"
                    and ability.get("damage") == "0"
                    and ability.get("applies_condition")
                    and "duration" not in ability
                    and (ability["name"], ability["applies_condition"]) not in rules.durationless_conditions
                ):
                    problems.append(f"{path}.duration: invalid")
                else:
                    combat_entry(ability, path)
    if "resistance_tags" in creature:
        try:
            validate_enemy_resistance_tags([{"id": "resistance_tags", "resistance_tags": creature["resistance_tags"]}])
        except ValueError as exc:
            problems.append(str(exc))
    if not loot_ids:
        raise ValueError("loot catalog is empty")
    if creature["loot_table_id"] not in loot_ids:
        problems.append("loot_table_id: unknown loot table")
    if "legendary" in creature:
        problems.extend(
            legendary_problems(
                creature["legendary"], lambda identifier, kind: _legendary_binding(creature, rules, identifier, kind)
            )
        )
    hollow = creature["hollow"]
    if creature["category"] == "hollow":
        hollow = {**hollow, "corruption_aura": int(hollow["corruption_aura"])}
    return problems + validate_traits(creature) + validate_turn_traits({**creature, "hollow": hollow})


def _sequence_problems(creature: dict) -> list[str]:
    sequence = creature["multiattack_sequence"]
    names = [attack["name"].casefold() for attack in creature["attacks"]]
    all_names = names + [active["name"].casefold() for active in creature["actives"]]
    problems = []
    if sequence["name"].casefold() in all_names:
        problems.append("multiattack_sequence.name: empty or colliding action name")
    if any(names.count(ref.casefold()) != 1 for ref in sequence["attacks"]):
        problems.append("multiattack_sequence.attacks: expected unambiguous attack reference")
    for role, refs in sequence.get("attacks_by_role", {}).items():
        if any(names.count(ref.casefold()) != 1 for ref in refs):
            problems.append(f"multiattack_sequence.attacks_by_role.{role}: expected unambiguous attack reference")
    return problems


def legendary_problems(legendary: object, binds: Callable[[str, object], bool]) -> list[str]:
    if not isinstance(legendary, dict) or legendary.keys() != {"points", "actions"}:
        return ["legendary: expected points and actions"]
    points, actions = legendary["points"], legendary["actions"]
    if type(points) is not int or points <= 0:
        return ["legendary.points: expected positive integer"]
    if not isinstance(actions, list) or not actions:
        return ["legendary.actions: expected nonempty array"]
    problems: list[str] = []
    seen = set()
    for index, action in enumerate(actions):
        path = f"legendary.actions[{index}]"
        if not isinstance(action, dict) or action.keys() != {"id", "kind", "cost"}:
            problems.append(f"{path}: expected id, kind and cost")
            continue
        identifier, kind, cost = action["id"], action["kind"], action["cost"]
        if not isinstance(identifier, str) or not identifier.strip() or identifier in seen:
            problems.append(f"{path}.id: expected unique nonempty action id")
        else:
            seen.add(identifier)
            if not binds(identifier, kind):
                problems.append(f"{path}.id: no matching legendary action binding")
        if type(cost) is not int or not 0 < cost <= points:
            problems.append(f"{path}.cost: expected positive integer within budget")
    return problems


def _legendary_binding(creature: dict, rules: CreatureRules, identifier: str, kind: object) -> bool:
    if kind == "attack":
        return (
            sum(
                attack["name"] == identifier and attack["damage"] not in ("", "0", "0d0")
                for attack in creature["attacks"]
            )
            == 1
        )
    return (kind, identifier) in rules.legendary_bindings and sum(
        active["name"] == identifier for active in creature["actives"]
    ) == 1
