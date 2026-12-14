"""Pure catalog-to-runtime translation, before encounter role overlays."""

from copy import deepcopy
from typing import Any

from action_contracts import validate_recharge
from combat_init_validation import validate_enemy_action_shapes
from creature_combat_effects import deferred_effects
from creature_schema import normalize_attack_integers, validate_creature_stat_block
from encounter_actions import action_kind, validate_encounter_actions
from encounter_references import NAMED_INTEGRATIONS
from encounter_registry import produce_participant_marks
from encounter_roles import derive_role_stats

_ATTRIBUTES = dict(
    zip(
        ("STR", "DEX", "CON", "INT", "WIS", "CHA"),
        ("strength", "dexterity", "constitution", "intelligence", "wisdom", "charisma"),
        strict=True,
    )
)


def _action(source):
    action = deepcopy(source)
    damage = action.get("damage")
    if isinstance(damage, str) and damage.isdecimal():
        amount = int(damage)
        action["damage"] = f"1d1+{amount - 1}" if amount else "0"
    properties = list(action.get("properties", []))
    if action.get("type") == "ranged":
        properties.append("ranged")
    if action.get("type") == "area":
        properties.append("aoe")
    kind = action_kind(action)
    if "recharge" in action:
        validate_recharge(action["recharge"], f"action {action.get('name')!r}.recharge")
    if kind == "healing" or action.get("self_heal"):
        properties.append("healing")
    if kind in ("command", "prepare_attack"):
        properties.append("buff")
    action["properties"] = list(dict.fromkeys(properties))
    if kind == "attack" and "to_hit" in action:
        action["attack_source"] = "catalog"
    return action


def _translate(row, encounter_id, enemy_id, role, loot_ids, regions_allowed):
    problems = validate_creature_stat_block(row, loot_ids=loot_ids, regions_allowed=regions_allowed)
    if problems:
        names = [
            a.get("name")
            for group in ("attacks", "actives")
            if isinstance(row, dict) and isinstance(row.get(group), list)
            for a in row[group]
            if isinstance(a, dict)
        ]
        raise ValueError(f"actions {names!r}: " + "; ".join(problems))
    for key, value in (("encounter_id", encounter_id), ("enemy_id", enemy_id)):
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{key}: expected nonempty identity")
    hollow = None
    if row["category"] == "hollow":
        hollow = {
            **row["hollow"],
            **{key: int(row["hollow"][key]) for key in ("corruption_aura", "resonance_on_death")},
        }
    row = {**row, "hollow": hollow, "attacks": [normalize_attack_integers(attack) for attack in row["attacks"]]}
    named = row["id"] in NAMED_INTEGRATIONS and hollow is not None and hollow["class"] == "named"
    choir = named and row["id"] == "hollow_choir"
    still = named and row["id"] == "hollow_still"
    if named and role in ("minion", "standard", "elite", "boss", "named"):
        role = "named"
    if role not in ("minion", "standard", "elite", "boss") and not named:
        raise ValueError(f"unsupported role {role!r}; Named/custom mechanics require authored integration")
    category = row["category"]
    if category == "hollow":
        cls = row["hollow"]["class"]
        if cls == "named" and not named:
            raise ValueError("unsupported Named/custom hollow mechanics")
        category = "named" if named else f"hollow_{cls}"
    if any(save not in _ATTRIBUTES for save in row["save_proficiencies"]):
        raise ValueError("save_proficiencies: unknown attribute")
    actions = [_action(attack) for attack in row["attacks"]]
    names = {a["name"] for a in actions}
    if len(names) != len(actions):
        raise ValueError("attacks: duplicate action name")
    for source in row["actives"]:
        if source["name"] in names:
            if row["id"] == "hollow_mawling" and source["name"] == "Lunge" and "kind" not in source:
                continue
            raise ValueError(f"action {source['name']!r}: unexpected duplicate")
        if "kind" in source:
            actions.append(_action(source))
            names.add(source["name"])
    sequence = row.get("multiattack_sequence")
    selected_sequence = None
    if sequence is not None and role != "minion":
        selected_sequence = {
            "name": sequence["name"],
            "attacks": deepcopy(sequence.get("attacks_by_role", {}).get(role, sequence["attacks"])),
        }
    enemy: dict[str, Any] = {key: int(row[key]) for key in ("hp", "ac", "level", "tier", "speed")}
    enemy.update(
        id=enemy_id,
        name=row["name"],
        loot_table_id=row["loot_table_id"],
        creature_id=row["id"],
        encounter_family=row.get("encounter_family"),
        fly_speed=int(row["fly_speed"]) if "fly_speed" in row else None,
        flyby=any(p.get("flyby") is True for p in row["passives"]),
        damage_affinities=deepcopy(row.get("damage_affinities", {})),
        resist_nonmagical_physical=row.get("resist_nonmagical_physical", False),
        unholy_fortitude=deepcopy(row.get("unholy_fortitude")),
        corruption_field=deepcopy(row.get("corruption_field")),
        regeneration=deepcopy(row.get("regeneration")),
        tags=deepcopy(row.get("tags", [])),
        encounter_id=encounter_id,
        category=category,
        xp_value=int(row["xp_reward"]),
        attributes={_ATTRIBUTES[k]: int(v) for k, v in row["attributes"].items()},
        saving_throw_proficiencies=[_ATTRIBUTES[k] for k in row["save_proficiencies"]],
        resistance_tags=deepcopy(row.get("resistance_tags", [])),
        action_pool=actions,
        legendary=deepcopy(row.get("legendary")),
        signature_ability=deepcopy(row.get("signature_ability")),
        catalog_narration=deepcopy(row["narration"]),
        catalog_audio=deepcopy(row["audio"]),
        deferred_effects=deferred_effects(row, composite=role != "minion"),
        turn_start_damage=deepcopy(
            next((p["turn_start_damage"] for p in row["passives"] if "turn_start_damage" in p), None)
        ),
        multiattack_sequence=None if still else selected_sequence,
        condition_immunities={"grappled": "No Physical Form", "restrained": "No Physical Form"} if choir else {},
        family_marks=produce_participant_marks(row, enemy_id),
        hollow={key: hollow[key] for key in ("corruption_aura", "resonance_on_death")} if hollow is not None else None,
    )
    validate_enemy_action_shapes([enemy])
    validate_encounter_actions([enemy])
    enemy = derive_role_stats(enemy, role)
    if not still and not any(
        action_kind(a) == "attack" and a.get("damage") not in (None, "", "0", "0d0") for a in enemy["action_pool"]
    ):
        raise ValueError("action_pool: no usable damaging attack after role derivation")
    return enemy


def translate_creature(row, *, encounter_id, enemy_id, role, loot_ids, regions_allowed):
    creature_id = row.get("id") if isinstance(row, dict) else "<missing>"
    try:
        return _translate(row, encounter_id, enemy_id, role, loot_ids, regions_allowed)
    except ValueError as exc:
        raise ValueError(f"creature {creature_id!r}, encounter {encounter_id!r}, enemy {enemy_id!r}: {exc}") from exc
