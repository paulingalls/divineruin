"""Validation for the bestiary's universal creature stat block."""

import json
import re
from collections.abc import Callable, Collection
from pathlib import Path

from action_contracts import (
    CHOIR_EFFECT_FIELDS,
    EXECUTABLE_KINDS,
    STRUCTURED_FIELDS,
    validate_action_extensions,
    validate_recharge,
)
from action_contracts_still import STILL_FIELDS
from combat_damage_affinity import validate_traits
from combat_init_validation import validate_enemy_action_shapes, validate_enemy_resistance_tags
from creature_turn_traits import validate_turn_traits
from encounter_actions import validate_encounter_actions
from terrain import TerrainType
from world_regions import region_ids

CATEGORIES = ("hollow", "beast", "humanoid", "construct", "undead", "elemental")
ATTACK_TYPES = ("melee", "ranged", "area")
HOLLOW_CLASSES = ("drift", "rend", "wrack", "named")
ATTRIBUTES = ("STR", "DEX", "CON", "INT", "WIS", "CHA")
LOOT_CATALOG = Path(__file__).resolve().parents[2] / "content/loot_tables.json"


def validate_creature_stat_block(
    creature: object, *, loot_ids: Collection[str] | None = None, regions_allowed: Collection[str] | None = None
) -> list[str]:
    problems: list[str] = []
    if not isinstance(creature, dict):
        return ["creature: expected object"]

    def field(obj: dict, key: str, path: str, kind: str, nullable: bool = False, required: bool = True):
        name = f"{path}.{key}" if path else key
        if key not in obj:
            if required:
                problems.append(f"{name}: required")
            return None
        value = obj[key]
        if nullable and value is None:
            return value
        valid = {
            "string": lambda v: isinstance(v, str),
            "integer": lambda v: type(v) is int,
            "boolean": lambda v: type(v) is bool,
            "object": lambda v: isinstance(v, dict),
            "array": lambda v: isinstance(v, list),
        }[kind](value)
        if not valid:
            problems.append(f"{name}: expected {kind}")
            return None
        return value

    def strings(values: list, path: str) -> None:
        for i, value in enumerate(values):
            if not isinstance(value, str):
                problems.append(f"{path}[{i}]: expected string")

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
            validate_enemy_action_shapes(enemies)
            validate_encounter_actions(enemies)
        except ValueError as exc:
            problems.append(str(exc))

    for key in ("id", "name"):
        field(creature, key, "", "string")
    category = field(creature, "category", "", "string")
    if isinstance(category, str) and category not in CATEGORIES:
        problems.append("category: expected " + "|".join(CATEGORIES))
    tier = field(creature, "tier", "", "integer")
    if type(tier) is int and tier not in (1, 2, 3, 4):
        problems.append("tier: expected integer 1-4")
    allowed_regions = region_ids() if regions_allowed is None else regions_allowed
    home_region = field(creature, "home_region", "", "string")
    if isinstance(home_region, str) and home_region != "multi_region" and home_region not in allowed_regions:
        problems.append("home_region: unknown region")
    regions = field(creature, "regions", "", "array")
    if isinstance(regions, list):
        if not regions:
            problems.append("regions: expected non-empty array")
        for i, region in enumerate(regions):
            if not isinstance(region, str) or region not in allowed_regions:
                problems.append(f"regions[{i}]: unknown region")
    terrains = field(creature, "terrains", "", "array")
    if isinstance(terrains, list):
        if not terrains:
            problems.append("terrains: expected non-empty array")
        for i, terrain in enumerate(terrains):
            if not isinstance(terrain, str):
                problems.append(f"terrains[{i}]: expected string")
            elif terrain not in TerrainType:
                problems.append(f"terrains[{i}]: unknown terrain")
    field(creature, "description", "", "string")
    for key in ("level", "hp", "ac", "speed"):
        field(creature, key, "", "integer")
    fly_speed = creature.get("fly_speed")
    if "fly_speed" in creature and (type(fly_speed) is not int or fly_speed <= 0):
        problems.append("fly_speed: expected positive integer")
    attributes = field(creature, "attributes", "", "object")
    if isinstance(attributes, dict):
        for key in ATTRIBUTES:
            field(attributes, key, "attributes", "integer")
    saves = field(creature, "save_proficiencies", "", "array")
    if isinstance(saves, list):
        strings(saves, "save_proficiencies")
    attacks = field(creature, "attacks", "", "array")
    if isinstance(attacks, list):
        for i, attack in enumerate(attacks):
            path = f"attacks[{i}]"
            before = len(problems)
            if not isinstance(attack, dict):
                problems.append(f"{path}: expected object")
                continue
            field(attack, "name", path, "string")
            kind = field(attack, "type", path, "string")
            if isinstance(kind, str) and kind not in ATTACK_TYPES:
                problems.append(f"{path}.type: expected melee|ranged|area")
            for key in ("reach", "to_hit"):
                field(attack, key, path, "integer")
            for key in ("damage", "damage_type"):
                field(attack, key, path, "string")
            field(attack, "special", path, "string", True)
            field(attack, "audio", path, "string")
            properties = field(attack, "properties", path, "array", required=False)
            if isinstance(properties, list):
                strings(properties, f"{path}.properties")
            for key, kind in (
                ("applies_condition", "string"),
                ("save", "string"),
                ("dc", "integer"),
                ("half_on_success", "boolean"),
                ("escape_dc", "integer"),
            ):
                field(attack, key, path, kind, required=False)
            if "kind" in attack and attack["kind"] != "attack":
                problems.append(f"{path}.kind: expected attack")
            if len(problems) == before:
                combat_entry(attack, path)
    field(creature, "multiattack", "", "string", True)
    if "multiattack_sequence" in creature:
        sequence = field(creature, "multiattack_sequence", "", "object")
        if isinstance(sequence, dict):
            name = field(sequence, "name", "multiattack_sequence", "string")
            entries = [a for a in (attacks or []) if isinstance(a, dict)]
            names = [a["name"].casefold() for a in entries if isinstance(a.get("name"), str)]
            actives = creature.get("actives")
            all_names = names + [
                a["name"].casefold()
                for a in (actives if isinstance(actives, list) else [])
                if isinstance(a, dict) and isinstance(a.get("name"), str)
            ]
            if not isinstance(name, str) or not name.strip() or name.casefold() in all_names:
                problems.append("multiattack_sequence.name: empty or colliding action name")

            def references(obj, key, path):
                refs = field(obj, key, path, "array")
                if isinstance(refs, list):
                    if not refs:
                        problems.append(f"{path}.{key}: expected non-empty array")
                    for ref in refs:
                        if not isinstance(ref, str) or names.count(ref.casefold()) != 1:
                            problems.append(f"{path}.{key}: expected unambiguous attack reference")

            references(sequence, "attacks", "multiattack_sequence")
            if "attacks_by_role" in sequence:
                path = "multiattack_sequence.attacks_by_role"
                overrides = field(sequence, "attacks_by_role", "multiattack_sequence", "object")
                if isinstance(overrides, dict):
                    for role in overrides:
                        if role not in ("elite", "boss"):
                            problems.append(f"{path}.{role}: unknown role")
                        else:
                            references(overrides, role, path)
    for group in ("passives", "actives", "reactions"):
        abilities = field(creature, group, "", "array")
        if isinstance(abilities, list):
            for i, ability in enumerate(abilities):
                path = f"{group}[{i}]"
                if (
                    isinstance(ability, dict)
                    and "turn_start_damage" in ability
                    and (
                        group != "passives"
                        or ability["turn_start_damage"]
                        != {
                            "trigger": "grappled_by_source",
                            "damage": "1d6",
                            "damage_type": "necrotic",
                        }
                    )
                ):
                    problems.append(f"{path}.turn_start_damage: invalid automatic damage")
                before = len(problems)
                if not isinstance(ability, dict):
                    problems.append(f"{path}: expected object")
                    continue
                if "flyby" in ability:
                    if group != "passives":
                        problems.append(f"{path}.flyby: only allowed on passives")
                    elif ability["flyby"] is not True:
                        problems.append(f"{path}.flyby: expected true")
                    elif "fly_speed" not in creature:
                        problems.append(f"{path}.flyby: requires fly_speed")
                for key in ("name", "description", "narration_cue"):
                    field(ability, key, path, "string")
                field(ability, "audio", path, "string", True)
                if (group != "actives" and ability.get("kind") != "spell_redirect") or (
                    ability.get("kind") not in EXECUTABLE_KINDS
                    and not (
                        ability.get("kind") in ("command", "accusation") and isinstance(ability.get("recharge"), dict)
                    )
                ):
                    field(ability, "recharge", path, "string", True)
                if (
                    group != "actives"
                    and "kind" not in ability
                    and any(k in ability for k in (*STRUCTURED_FIELDS, *CHOIR_EFFECT_FIELDS, *STILL_FIELDS))
                ):
                    problems.append(f"{path}.kind: required")
                if group == "reactions" and "kind" in ability:
                    try:
                        if ability["kind"] != "spell_redirect":
                            raise ValueError(f"{path}.kind: invalid")
                        validate_action_extensions(ability, path)
                    except ValueError as exc:
                        problems.append(str(exc))
                if group == "actives":
                    kind = field(ability, "kind", path, "string", required=False)
                    properties = field(ability, "properties", path, "array", required=False)
                    if isinstance(properties, list):
                        strings(properties, f"{path}.properties")
                    if kind is None and any(
                        k in ability for k in (*STRUCTURED_FIELDS, *CHOIR_EFFECT_FIELDS, *STILL_FIELDS)
                    ):
                        problems.append(f"{path}.kind: required")
                    if kind is not None and len(problems) == before:
                        if (
                            kind == "attack"
                            and ability.get("damage") == "0"
                            and ability.get("applies_condition")
                            and "duration" not in ability
                            and not (
                                creature.get("id") == "hollow_architect"
                                and ability.get("name") == "Entomb"
                                and ability["applies_condition"] == "restrained"
                            )
                        ):
                            problems.append(f"{path}.duration: invalid")
                        else:
                            combat_entry(ability, path)
    signature = field(creature, "signature_ability", "", "object", required=False)
    if isinstance(signature, dict):
        for key in ("name", "description"):
            field(signature, key, "signature_ability", "string")
        cue = signature.get("narration_cue")
        if not isinstance(cue, str) or not cue.strip():
            problems.append("signature_ability.narration_cue: invalid")
    tags = field(creature, "resistance_tags", "", "array", required=False)
    if isinstance(tags, list):
        try:
            validate_enemy_resistance_tags([{"id": "resistance_tags", "resistance_tags": tags}])
        except ValueError as exc:
            problems.append(str(exc))
    if "hollow" not in creature:
        problems.append("hollow: required")
    elif category == "hollow":
        hollow = creature["hollow"]
        if not isinstance(hollow, dict):
            problems.append("hollow: expected object")
        else:
            cls = field(hollow, "class", "hollow", "string")
            if isinstance(cls, str) and cls not in HOLLOW_CLASSES:
                problems.append("hollow.class: expected drift|rend|wrack|named")
            for key in ("corruption_aura", "resonance_on_death"):
                field(hollow, key, "hollow", "integer")
            field(hollow, "veil_effect", "hollow", "string")
            vulnerable = field(hollow, "vulnerable_to", "hollow", "array")
            if isinstance(vulnerable, list):
                for i, value in enumerate(vulnerable):
                    if not isinstance(value, str):
                        problems.append(f"hollow.vulnerable_to[{i}]: expected string")
    behavior = field(creature, "behavior", "", "object")
    if isinstance(behavior, dict):
        for key in ("tactics", "morale", "group_size"):
            field(behavior, key, "behavior", "string")
        environment = field(behavior, "environment", "behavior", "array")
        if isinstance(environment, list):
            for i, value in enumerate(environment):
                if not isinstance(value, str):
                    problems.append(f"behavior.environment[{i}]: expected string")
    narration = field(creature, "narration", "", "object")
    if isinstance(narration, dict):
        for key in ("first_sighting", "attack_cue", "wounded_cue", "death_cue", "ambient_cue"):
            field(narration, key, "narration", "string")
    audio = field(creature, "audio", "", "object")
    if isinstance(audio, dict):
        for key in ("ambient", "attack", "hit", "death"):
            field(audio, key, "audio", "string")
        special = field(audio, "special", "audio", "object")
        if isinstance(special, dict):
            for key, value in special.items():
                if not isinstance(value, str):
                    problems.append(f"audio.special.{key}: expected string")
    loot_id = field(creature, "loot_table_id", "", "string")
    if isinstance(loot_id, str):
        ids = loot_ids if loot_ids is not None else {row["id"] for row in json.loads(LOOT_CATALOG.read_text())}
        if not ids:
            raise ValueError("loot catalog is empty")
        if loot_id not in ids:
            problems.append("loot_table_id: unknown loot table")
    field(creature, "xp_reward", "", "integer")
    if "legendary" in creature:
        problems.extend(
            legendary_problems(
                creature["legendary"], lambda identifier, kind: _legendary_binding(creature, identifier, kind)
            )
        )
    return problems + validate_traits(creature) + validate_turn_traits(creature)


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


def _legendary_binding(creature: dict, identifier: str, kind: object) -> bool:
    if kind == "attack":
        attacks = creature.get("attacks")
        return (
            isinstance(attacks, list)
            and sum(
                isinstance(attack, dict)
                and attack.get("name") == identifier
                and isinstance(attack.get("damage"), str)
                and attack["damage"] not in ("", "0", "0d0")
                for attack in attacks
            )
            == 1
        )
    actives = creature.get("actives")
    return (
        (kind, identifier) in (("shift_wall", "Shift Wall"), ("reshape", "Reshape"))
        and creature.get("id") == "hollow_architect"
        and isinstance(actives, list)
        and sum(isinstance(active, dict) and active.get("name") == identifier for active in actives) == 1
    )
