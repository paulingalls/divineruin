"""Fold carried inventory protection into combat traits.

Presence in the inventory is activation. Equipment state and attunement are deliberately ignored
for every effect in this slice because neither has a production state producer.
"""

from dataclasses import dataclass, field

from check_resolution_save import VALID_SAVE_NAMES
from combat_spell_profile import DICE, HealProfile
from weapon_proficiency import validate_weapon_profile
from world_schema import validate_world_row

# What an item may declare condition_immunities AGAINST: the doc's 21 §Status Effects minus the four
# BENEFICIAL ones (blessed, shielded, enraged, inspired) and the engine-internal temporary_hollowed.
# _land_condition_on_one consults this dict on EVERY landing, ally buffs included, so a beneficial
# token here would let an item block its bearer from being HELPED — silently, since a False landing
# carries no packet signal to narrate. temporary_hollowed is not a status an item can ward: its one
# producer (combat_support's Hollowed rise) calls apply_condition directly, past that chokepoint.
# Listed rather than derived from CONDITION_CATALOG so a NEW catalog entry reds
# test_blockable_conditions_partition_the_condition_catalog until someone classifies it.
BLOCKABLE_CONDITIONS = frozenset(
    {
        "wounded",
        "stunned",
        "prone",
        "grappled",
        "restrained",
        "incapacitated",
        "paralyzed",
        "poisoned",
        "exhausted",
        "blinded",
        "frightened",
        "charmed",
        "taunted",
        "deafened",
        "shaken",
        "crippled",
        "petrified",
        "cursed",
        "hollowed",
    }
)


@dataclass(frozen=True)
class CombatItemTraits:
    condition_immunities: dict[str, str] = field(default_factory=dict)
    save_advantages: dict[str, str] = field(default_factory=dict)
    advantage_vs: dict[str, str] = field(default_factory=dict)


CONSUME_PREFIX = "consume:"


def heal_profile(item_id: str, item: dict) -> HealProfile | None:
    effects = item.get("effects", [])
    profile = None
    for index, effect in enumerate(effects):
        field = f"Item {item_id!r}.effects[{index}]"
        if effect.get("type") != "heal":
            continue
        if profile is not None:
            raise ValueError(f"{field} duplicates the heal effect")
        amount = effect.get("amount")
        if not isinstance(amount, str) or not DICE.fullmatch(amount):
            raise ValueError(f"{field}.amount must be positive dice")
        profile = HealProfile(dice=amount, recipients="single")
    return profile


def parse_item_row(item_id: str, data: dict) -> dict:
    validate_world_row("items", "items.json", item_id, data)
    validate_weapon_profile(item_id, data)
    heal_profile(item_id, data)
    for index, effect in enumerate(data["effects"]):
        for field_name, allowed in (
            ("condition_immunities", BLOCKABLE_CONDITIONS),
            ("save_advantages", VALID_SAVE_NAMES),
        ):
            for token in effect.get(field_name, []):
                if token not in allowed:
                    raise ValueError(f"Item {item_id!r}.effects[{index}].{field_name} has unknown token {token!r}")

    if "damage_bonus" in data:
        return {**data, "damage_bonus": int(data["damage_bonus"])}
    return data


def combat_traits(inventory: list[dict]) -> CombatItemTraits:
    collected: dict[str, dict[str, set[str]]] = {
        "condition_immunities": {},
        "save_advantages": {},
        "advantage_vs": {},
    }
    for item in inventory:
        for effect in item.get("effects", ()):
            for field_name, values in collected.items():
                for token in effect.get(field_name, ()):
                    values.setdefault(token, set()).add(item["name"])
    return CombatItemTraits(
        **{
            field_name: {token: ", ".join(sorted(names)) for token, names in tokens.items()}
            for field_name, tokens in collected.items()
        }
    )
