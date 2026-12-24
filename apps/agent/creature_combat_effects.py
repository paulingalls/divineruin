"""Retain DM guidance for effects without structured combat consumers."""

from copy import deepcopy

import encounter_registry
from combat_damage_affinity import DAMAGE_TYPES
from encounter_family_content import CREATURE_ACTION_GROUPS, CreatureRules

_DEFAULT_RULES = CreatureRules()

_EXECUTED_PASSIVES = {
    ("hollow_knight", "Corrupted Resilience"): None,
    ("war_golem", "Resistance"): None,
    ("deepstone_guardian", "Resistance"): None,
    ("corrupted_barkwalker", "Vulnerability to Fire"): None,
    ("corrupted_barkwalker", "Resistance"): None,
    ("dire_bear", "Thick Hide"): None,
    ("war_golem", "Damage Immunity"): None,
    ("deepstone_guardian", "Damage Immunity"): None,
    ("hollow_weaver", "Fragile Form"): None,
    ("cave_drake", "Scales"): "Climbs 30 ft and burrows 10 ft.",
    ("tidecaller_eel", "Electricity Absorption"): "Heals HP equal to lightning damage dealt to it.",
    ("thunderbird", "Lightning Absorption"): "Heals equal to lightning damage dealt to it.",
}


def deferred_effects(row, *, composite=False):
    rules = encounter_registry.creature_rules(row["encounter_family"]) if "encounter_family" in row else _DEFAULT_RULES
    if rules.all_effects_executed:
        return []
    effects = []
    descriptions: dict[str | None, str] = dict(rules.deferred_kind_descriptions)
    for group in CREATURE_ACTION_GROUPS:
        for source in row[group]:
            key = (row["id"], source["name"])
            if key in (("hollow_knight", "Corrupted Blade"), ("hollow_knight", "Unholy Fortitude")):
                continue
            if source["name"] in rules.executed_action_names:
                continue
            if key == ("hollow_knight", "Dissolution Strike"):
                source = {
                    "name": source["name"],
                    "description": "On hit, 5 ft of ground becomes corrupted terrain for 1 minute.",
                }
            if row["id"] == "hollow_riftbreaker":
                if source["name"] in {"Regeneration", "Corruption Pulse", "Absorb Magic", "Corruption Wave"}:
                    continue
                residuals = {
                    "Corruption Field": "Organic matter degrades; plants die, water darkens, stone becomes brittle.",
                    "Reality Crush": "Ground cracks and structures collapse.",
                }
                if source["name"] in residuals:
                    source = {"name": source["name"], "description": residuals[source["name"]]}
            if group == "passives" and key in _EXECUTED_PASSIVES:
                residual = _EXECUTED_PASSIVES[key]
                if residual is None:
                    continue
                source = {**source, "description": residual}
            text = source.get("special", source.get("description")) if group == "attacks" else source.get("description")
            kind = source.get("kind")
            if kind in rules.executed_action_kinds or (rules.executes_resolution and "resolution" in source):
                continue
            if (description := descriptions.get(kind)) is not None:
                source = {"name": source["name"], "description": description}
            if "turn_start_damage" in source:
                continue
            if "durability_rider" in source:
                continue
            if not text:
                continue
            effects.append(
                {
                    "group": group,
                    "name": source["name"],
                    "source": deepcopy(source),
                    "reason": "Authored prose is DM guidance; only structured fields execute.",
                }
            )
    for group in ("multiattack", "signature_ability", "hollow"):
        if group == "multiattack" and composite and row.get("multiattack_sequence"):
            continue
        source = deepcopy(row.get(group))
        if (
            group == "hollow"
            and row["category"] == "hollow"
            and (row["hollow"]["class"] != "named" or rules.hollow_metadata_executed)
        ):
            source.pop("corruption_aura")
            source.pop("resonance_on_death")
        if group == "hollow" and source:
            source["vulnerable_to"] = [
                v for v in source["vulnerable_to"] if v not in (*DAMAGE_TYPES, "physical_damage")
            ]
        if source:
            name = source.get("name", group) if isinstance(source, dict) else source
            effects.append(
                {
                    "group": group,
                    "name": name,
                    "source": deepcopy(source),
                    "reason": "Narrative guidance; no automatic combat consumer.",
                }
            )
    return effects
