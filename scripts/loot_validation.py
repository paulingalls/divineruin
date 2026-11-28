"""Authored loot-table checks the seeder runs before a reseed commits."""

import random

from dice import roll
from rules_engine import SKILL_TIER_ORDER, SKILLS


class _MinimumRoll(random.Random):
    def randint(self, a: int, b: int) -> int:
        return a


def validate_loot_table(table: dict, faction_ids: frozenset[str] = frozenset()) -> list[str]:
    """Validate authored loot data. M34 harvesting enforces requirements; loot rolls do not.

    An authored ``stolen_from`` is ``""`` (stolen, no faction) or a seeded faction id.
    """
    table_id = table.get("id", "?")
    errors: list[str] = []
    if not table.get("drops"):
        errors.append(f"Loot table '{table_id}' drops must be non-empty")
    if "hollow_residue" in table and type(table["hollow_residue"]) is not bool:
        errors.append(f"Loot table '{table_id}' hollow_residue must be a bool")
    for drop in table.get("drops") or []:
        item_id = drop.get("item_id", "?")
        label = f"Loot table '{table_id}' drop '{item_id}'"
        chance = drop.get("chance")
        if type(chance) not in (int, float) or not 0 <= chance <= 1:
            errors.append(f"{label} chance must be in [0,1]")
        quantity = drop.get("quantity")
        if type(quantity) is int:
            if quantity < 1:
                errors.append(f"{label} quantity must be positive")
        elif isinstance(quantity, str):
            try:
                if roll(quantity, rng=_MinimumRoll()).total < 1:
                    errors.append(f"{label} quantity must have a positive minimum")
            except ValueError:
                errors.append(f"{label} quantity must be valid dice notation")
        else:
            errors.append(f"{label} quantity must be an int or dice notation")
        if "stolen_from" in drop and drop["stolen_from"] != "" and drop["stolen_from"] not in faction_ids:
            errors.append(f'{label} stolen_from must be "" or a known faction id')
        if "requires" not in drop:
            continue
        requirements = drop["requires"]
        if not isinstance(requirements, list):
            errors.append(f"{label} requires must be a list")
            continue
        for requirement in requirements:
            if not isinstance(requirement, dict) or set(requirement) != {
                "skill",
                "tier",
            }:
                errors.append(f"{label} requires entries must have skill and tier")
                continue
            if type(requirement["skill"]) is not str or requirement["skill"] not in SKILLS:
                errors.append(f"{label} unknown skill {requirement['skill']!r}")
            if type(requirement["tier"]) is not str or requirement["tier"] not in SKILL_TIER_ORDER:
                errors.append(f"{label} unknown tier {requirement['tier']!r}")
    return errors
