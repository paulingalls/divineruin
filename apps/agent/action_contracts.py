"""Catalog executable extensions shared with the combat load boundary."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Never

import conditions

if TYPE_CHECKING:
    from encounter_family_content import CreatureRules

REACTION_KINDS = ("spell_redirect",)
CHOIR_EFFECT_KINDS = ("charm", "silence", *REACTION_KINDS)
_COMMON_KINDS = (
    "attack",
    "healing",
    "prepare_attack",
    "summon_constructs",
    *CHOIR_EFFECT_KINDS,
)
STRIKE_FIELDS = ("damage", "damage_type", "applies_condition", "save", "dc", "half_on_success", "escape_dc")
EFFECT_FIELDS = ("target_group", "healing", "advantage", "on_hit")


@dataclass(frozen=True)
class ActionContract:
    kinds: tuple[str, ...]
    kind_required_fields: tuple[str, ...]
    validate: Callable[[dict, str, str], None]


def family_action_contracts(rules: Mapping[str, CreatureRules] | None = None) -> tuple[ActionContract, ...]:
    if rules is None:
        from encounter_registry import family_creature_rules

        rules = family_creature_rules()
    return tuple(rule.action_contract for rule in rules.values() if rule.action_contract is not None)


def executable_kinds(contracts: tuple[ActionContract, ...] | None = None) -> tuple[str, ...]:
    if contracts is None:
        contracts = family_action_contracts()
    return (*_COMMON_KINDS, *(kind for contract in contracts for kind in contract.kinds))


def kind_required_fields(contracts: tuple[ActionContract, ...] | None = None) -> tuple[str, ...]:
    if contracts is None:
        contracts = family_action_contracts()
    return (*STRUCTURED_FIELDS, *CHOIR_EFFECT_FIELDS, *(key for c in contracts for key in c.kind_required_fields))


def invalid(path: str) -> Never:
    raise ValueError(f"{path}: invalid")


def positive_integer(value: object) -> bool:
    return type(value) is int and value > 0


def validate_recharge(value: object, path: str) -> None:
    if not isinstance(value, dict):
        invalid(path)
    kind = value.get("kind")
    if kind not in ("roll", "encounter", "round"):
        invalid(f"{path}.kind")
    fields = ("kind", "die", "threshold") if kind == "roll" else ("kind", "uses")
    for key in value:
        if key not in fields:
            invalid(f"{path}.{key}")
    if kind == "roll":
        if type(value.get("die")) is not int or value["die"] != 6:
            invalid(f"{path}.die")
        if not positive_integer(value.get("threshold")) or value["threshold"] > 6:
            invalid(f"{path}.threshold")
    elif not positive_integer(value.get("uses")):
        invalid(f"{path}.uses")


def validate_action_extensions(action: dict, path: str, *, contracts: tuple[ActionContract, ...] | None = None) -> None:
    if contracts is None:
        contracts = family_action_contracts()
    if "shape" in action and (
        action["shape"] != "cone" or action.get("type") != "area" or not positive_integer(action.get("reach"))
    ):
        invalid(f"{path}.shape")
    kind = action.get("kind", "attack")
    if kind == "summon_constructs":
        validate_summon(action, path, contracts=contracts)
        return
    if "summon" in action:
        invalid(f"{path}.summon")
    for contract in contracts:
        contract.validate(action, path, kind)
    if any(kind in contract.kinds for contract in contracts):
        return
    validate_weapon_riders(action, path)
    validate_durability_rider(action, path)
    validate_resolution(action, path)
    if kind not in CHOIR_EFFECT_KINDS and any(key in action for key in CHOIR_EFFECT_FIELDS):
        invalid(f"{path}.kind")
    if kind in CHOIR_EFFECT_KINDS:
        validate_choir_effect(action, path)
        return
    if "attack_source" in action:
        if kind != "attack" or action["attack_source"] != "catalog":
            invalid(f"{path}.attack_source")
        save_only = (
            action.get("resolution") == "save"
            or action.get("half_on_success") is True
            or action.get("damage") in ("0", 0)
        )
        if not save_only and type(action.get("to_hit")) is not int:
            invalid(f"{path}.to_hit")
    if "self_heal" in action and (
        kind != "attack" or action["self_heal"] != "damage_dealt" or action.get("damage") in (None, "", "0", 0)
    ):
        invalid(f"{path}.self_heal")
    if kind in _COMMON_KINDS and "recharge" in action:
        validate_recharge(action["recharge"], f"{path}.recharge")
    if "advantage" in action and type(action["advantage"]) is not bool:
        invalid(f"{path}.advantage")
    if "duration" in action and not positive_integer(action["duration"]):
        invalid(f"{path}.duration")
    if kind == "attack":
        if action.get("kind") == "attack":
            for key in ("damage", "damage_type"):
                if not isinstance(action.get(key), str):
                    invalid(f"{path}.{key}")
        if action.get("kind") == "attack":
            for key in ("applies_condition", "save", "dc", "half_on_success", "escape_dc"):
                if key not in action:
                    continue
                expected = bool if key == "half_on_success" else int if key in ("dc", "escape_dc") else str
                if type(action[key]) is not expected:
                    invalid(f"{path}.{key}")
        if action.get("kind") == "attack" and action.get("damage") == "0":
            if not isinstance(action.get("applies_condition"), str) or not action["applies_condition"]:
                invalid(f"{path}.applies_condition")
            if action.get("damage_type") != "none":
                invalid(f"{path}.damage_type")
        forbidden = ("target_group", "healing", "on_hit")
    elif kind in ("healing", "prepare_attack"):
        forbidden = STRIKE_FIELDS
        if kind == "healing":
            if not positive_integer(action.get("reach")):
                invalid(f"{path}.reach")
            forbidden += ("advantage", "on_hit")
            if action.get("target_group") != "allied_bandits":
                invalid(f"{path}.target_group")
            healing = action.get("healing")
            if not isinstance(healing, str) or not re.fullmatch(r"[1-9][0-9]*d[1-9][0-9]*(?:\+[0-9]+)?", healing):
                invalid(f"{path}.healing")
        else:
            forbidden += ("target_group", "healing")
            rider = action.get("on_hit")
            if not isinstance(rider, dict):
                invalid(f"{path}.on_hit")
            if "damage" in rider:
                if "advantage" in action:
                    invalid(f"{path}.advantage")
                validate_damage_rider(rider, f"{path}.on_hit", "damage")
                if rider.get("ignores_resistance") is not True:
                    invalid(f"{path}.on_hit.ignores_resistance")
            else:
                if action.get("advantage") is not True:
                    invalid(f"{path}.advantage")
                if (
                    not isinstance(rider.get("applies_condition"), str)
                    or rider["applies_condition"] not in conditions.CONDITION_CATALOG
                ):
                    invalid(f"{path}.on_hit.applies_condition")
                if not positive_integer(rider.get("duration")):
                    invalid(f"{path}.on_hit.duration")
                for key in rider:
                    if key not in ("applies_condition", "duration"):
                        invalid(f"{path}.on_hit.{key}")
    else:
        forbidden = EFFECT_FIELDS
    for key in forbidden:
        if key in action:
            invalid(f"{path}.{key}")


def validate_summon(action: dict, path: str, *, contracts: tuple[ActionContract, ...]) -> None:
    for key in action:
        if key not in ("kind", "name", "description", "narration_cue", "audio", "properties", "recharge", "summon"):
            invalid(f"{path}.{key}")
    recharge = action.get("recharge")
    validate_recharge(recharge, f"{path}.recharge")
    if recharge != {"kind": "encounter", "uses": 1}:
        invalid(f"{path}.recharge")
    spec = action.get("summon")
    if not isinstance(spec, dict) or set(spec) != {"count_dice", "lifetime_rounds", "placement_radius_ft", "construct"}:
        invalid(f"{path}.summon")
    dice = spec["count_dice"]
    if not isinstance(dice, str) or not re.fullmatch(r"[1-9][0-9]*d[1-9][0-9]*", dice):
        invalid(f"{path}.summon.count_dice")
    for key in ("lifetime_rounds", "placement_radius_ft"):
        if not positive_integer(spec[key]):
            invalid(f"{path}.summon.{key}")
    construct = spec["construct"]
    if not isinstance(construct, dict) or set(construct) != {"hp", "ac", "speed", "slam"}:
        invalid(f"{path}.summon.construct")
    for key in ("hp", "ac", "speed"):
        if not positive_integer(construct[key]):
            invalid(f"{path}.summon.construct.{key}")
    slam = construct["slam"]
    slam_path = f"{path}.summon.construct.slam"
    if not isinstance(slam, dict) or set(slam) - {
        "name",
        "type",
        "reach",
        "to_hit",
        "damage",
        "damage_type",
        "special",
        "audio",
    }:
        invalid(slam_path)
    if slam.get("type") != "melee" or not positive_integer(slam.get("reach")):
        invalid(f"{slam_path}.reach")
    if not isinstance(slam.get("name"), str) or not slam["name"].strip():
        invalid(f"{slam_path}.name")
    if "special" not in slam or (slam["special"] is not None and not isinstance(slam["special"], str)):
        invalid(f"{slam_path}.special")
    if not isinstance(slam.get("audio"), str):
        invalid(f"{slam_path}.audio")
    validate_action_extensions({**slam, "kind": "attack", "attack_source": "catalog"}, slam_path, contracts=contracts)
    from combat_damage_affinity import DAMAGE_TYPES

    if not re.fullmatch(r"[1-9][0-9]*d[1-9][0-9]*(?:\+[0-9]+)?", slam["damage"]):
        invalid(f"{slam_path}.damage")
    if slam["damage_type"] not in DAMAGE_TYPES:
        invalid(f"{slam_path}.damage_type")


STRUCTURED_FIELDS = ("resolution", "save_success_damage", "conditions_on_failure", "conditions_on_success")


def validate_resolution(action, path):
    if not any(key in action for key in STRUCTURED_FIELDS):
        return
    mode = action.get("resolution")
    if action.get("kind", "attack") != "attack" or mode not in ("save", "hit_then_save"):
        invalid(f"{path}.resolution")
    if any(key in action for key in ("applies_condition", "duration", "half_on_success", "escape_dc")):
        invalid(f"{path}.resolution")
    if not isinstance(action.get("save"), str) or action["save"].lower() not in (
        "str",
        "dex",
        "con",
        "int",
        "wis",
        "cha",
        "strength",
        "dexterity",
        "constitution",
        "intelligence",
        "wisdom",
        "charisma",
    ):
        invalid(f"{path}.save")
    if not positive_integer(action.get("dc")):
        invalid(f"{path}.dc")
    if not isinstance(action.get("damage"), str) or not re.fullmatch(
        r"[1-9][0-9]*d[1-9][0-9]*(?:[+-][0-9]+)?", action["damage"]
    ):
        invalid(f"{path}.damage")
    if not isinstance(action.get("damage_type"), str) or not action["damage_type"]:
        invalid(f"{path}.damage_type")
    if not positive_integer(action.get("reach")) or action.get("type") not in ("area", "ranged", "melee"):
        invalid(f"{path}.reach")
    if mode == "save":
        if action.get("save_success_damage") not in ("none", "half"):
            invalid(f"{path}.save_success_damage")
        if "to_hit" in action and (type(action["to_hit"]) is not int or action["to_hit"] != 0):
            invalid(f"{path}.to_hit")
    elif "save_success_damage" in action or type(action.get("to_hit")) is not int:
        invalid(f"{path}.to_hit")
    for key in ("conditions_on_failure", "conditions_on_success"):
        riders = action.get(key)
        if not isinstance(riders, list):
            invalid(f"{path}.{key}")
        seen = set()
        for rider in riders:
            if not isinstance(rider, dict):
                invalid(f"{path}.{key}")
            condition = rider.get("applies_condition")
            fields = (
                {"applies_condition", "duration", "stage"}
                if condition == "hollowed"
                else {"applies_condition", "duration"}
            )
            if set(rider) != fields:
                invalid(f"{path}.{key}")
            if condition == "hollowed" and (type(rider["stage"]) is not int or rider["stage"] != 1):
                invalid(f"{path}.{key}.stage")
            if not isinstance(condition, str) or condition not in conditions.CONDITION_CATALOG or condition in seen:
                invalid(f"{path}.{key}.applies_condition")
            seen.add(condition)
            if not positive_integer(rider["duration"]) and not (
                rider["duration"] is None and condition in ("prone", "hollowed")
            ):
                invalid(f"{path}.{key}.duration")


CHOIR_EFFECT_FIELDS = ("duration_dice", "movement", "radius_ft", "rounds", "trigger", "redirect")


def validate_choir_effect(action, path):
    kind = action["kind"]
    if any(key in action for key in (*STRIKE_FIELDS, *EFFECT_FIELDS, *STRUCTURED_FIELDS, "duration", "to_hit")):
        allowed = ("save", "dc") if kind != "silence" else ()
        for key in (*STRIKE_FIELDS, *EFFECT_FIELDS, *STRUCTURED_FIELDS, "duration", "to_hit"):
            if key in action and key not in allowed:
                invalid(f"{path}.{key}")
    fields = {
        "charm": ("duration_dice", "movement"),
        "silence": ("radius_ft", "rounds"),
        "spell_redirect": ("trigger", "redirect"),
    }[kind]
    for key in CHOIR_EFFECT_FIELDS:
        if key in action and key not in fields:
            invalid(f"{path}.{key}")
    if kind in ("charm", "spell_redirect"):
        if not isinstance(action.get("save"), str) or action["save"].lower() not in ("wis", "wisdom"):
            invalid(f"{path}.save")
        if not positive_integer(action.get("dc")):
            invalid(f"{path}.dc")
    if kind == "charm":
        if action.get("duration_dice") != "1d4" or action.get("movement") != "approach_source":
            invalid(f"{path}.duration_dice")
    elif kind == "silence":
        if not positive_integer(action.get("radius_ft")) or not positive_integer(action.get("rounds")):
            invalid(f"{path}.radius_ft")
    elif action.get("trigger") != "verbal_spell" or action.get("redirect") != "caster":
        invalid(f"{path}.trigger")
    if kind in REACTION_KINDS and action.get("recharge") is not None:
        invalid(f"{path}.recharge")
    if "recharge" in action and not (kind in REACTION_KINDS and action["recharge"] is None):
        validate_recharge(action["recharge"], f"{path}.recharge")


def validate_durability_rider(action, path):
    if "durability_rider" not in action:
        return
    rider = action["durability_rider"]
    path = f"{path}.durability_rider"
    if (
        action.get("kind", "attack") != "attack"
        or "resolution" in action
        or "applies_condition" in action
        or action.get("half_on_success")
    ):
        invalid(path)
    if not isinstance(rider, dict) or set(rider) != {"save", "dc", "dice", "target"}:
        invalid(path)
    if rider["save"] not in ("STR", "DEX", "CON", "INT", "WIS", "CHA"):
        invalid(f"{path}.save")
    if not positive_integer(rider["dc"]):
        invalid(f"{path}.dc")
    if not isinstance(rider["dice"], str) or not re.fullmatch(r"[1-9][0-9]*d[1-9][0-9]*", rider["dice"]):
        invalid(f"{path}.dice")
    if rider["target"] != "selected_player_held_item":
        invalid(f"{path}.target")


def validate_damage_rider(rider, path, dice_key):
    from combat_damage_affinity import DAMAGE_TYPES

    if not isinstance(rider, dict):
        invalid(path)
    allowed = {dice_key, "damage_type"} | ({"ignores_resistance"} if dice_key == "damage" else set())
    for key in rider:
        if key not in allowed:
            invalid(f"{path}.{key}")
    if not isinstance(rider.get(dice_key), str) or not re.fullmatch(r"[1-9][0-9]*d[1-9][0-9]*", rider[dice_key]):
        invalid(f"{path}.{dice_key}")
    if rider.get("damage_type") not in DAMAGE_TYPES:
        invalid(f"{path}.damage_type")


def validate_weapon_riders(action, path):
    if "magical" in action and type(action["magical"]) is not bool:
        invalid(f"{path}.magical")
    if "bonus_damage" in action:
        validate_damage_rider(action["bonus_damage"], f"{path}.bonus_damage", "dice")
    if "critical_save" in action:
        rider = action["critical_save"]
        if not isinstance(rider, dict):
            invalid(f"{path}.critical_save")
        for key in rider:
            if key not in ("save", "dc", "applies_condition", "stage"):
                invalid(f"{path}.critical_save.{key}")
        if rider.get("save") not in ("STR", "DEX", "CON", "INT", "WIS", "CHA"):
            invalid(f"{path}.critical_save.save")
        if not positive_integer(rider.get("dc")):
            invalid(f"{path}.critical_save.dc")
        if (
            not isinstance(rider.get("applies_condition"), str)
            or rider["applies_condition"] not in conditions.CONDITION_CATALOG
        ):
            invalid(f"{path}.critical_save.applies_condition")
        if rider.get("applies_condition") == "hollowed":
            if type(rider.get("stage")) is not int or rider["stage"] != 1:
                invalid(f"{path}.critical_save.stage")
        elif "stage" in rider:
            invalid(f"{path}.critical_save.stage")
