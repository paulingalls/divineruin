"""Authored loot-table checks the seeder runs before a reseed commits."""

import random
from collections.abc import Collection

from dice import roll
from rules_engine import SKILL_TIER_ORDER, SKILLS


class _MinimumRoll(random.Random):
    def randint(self, a: int, b: int) -> int:
        return a


def validate_loot_table(table: dict, faction_ids: frozenset[str] = frozenset()) -> list[str]:
    """Validate authored loot data. M34 harvesting enforces requirements; loot rolls do not.

    An authored ``stolen_from`` is ``""`` (stolen, no faction) or a seeded faction id.
    """
    return [message for _, message in loot_table_errors(table, faction_ids)]


def loot_table_errors(table: dict, faction_ids: Collection[str] | None) -> list[tuple[str, str]]:
    table_id = table.get("id", "?")
    errors: list[tuple[str, str]] = []
    drops = table.get("drops")
    if not isinstance(drops, list) or not drops:
        errors.append(("drops", f"Loot table '{table_id}' drops must be a non-empty list"))
    if "hollow_residue" in table and type(table["hollow_residue"]) is not bool:
        errors.append(("hollow_residue", f"Loot table '{table_id}' hollow_residue must be a bool"))
    if not isinstance(drops, list):
        return errors
    for i, drop in enumerate(drops):
        field = f"drops[{i}]"
        if not isinstance(drop, dict):
            errors.append((field, f"Loot table '{table_id}' drop must be an object"))
            continue
        item_id = drop.get("item_id", "?")
        label = f"Loot table '{table_id}' drop '{item_id}'"
        chance = drop.get("chance")
        if type(chance) not in (int, float) or not 0 <= chance <= 1:
            errors.append((f"{field}.chance", f"{label} chance must be in [0,1]"))
        quantity = drop.get("quantity")
        if type(quantity) is int:
            if quantity < 1:
                errors.append((f"{field}.quantity", f"{label} quantity must be positive"))
        elif isinstance(quantity, str):
            try:
                if roll(quantity, rng=_MinimumRoll()).total < 1:
                    errors.append((f"{field}.quantity", f"{label} quantity must have a positive minimum"))
            except ValueError:
                errors.append((f"{field}.quantity", f"{label} quantity must be valid dice notation"))
        else:
            errors.append((f"{field}.quantity", f"{label} quantity must be an int or dice notation"))
        if "stolen_from" in drop:
            faction = drop["stolen_from"]
            if not isinstance(faction, str) or (faction and faction_ids is not None and faction not in faction_ids):
                errors.append((f"{field}.stolen_from", f'{label} stolen_from must be "" or a known faction id'))
        if "requires" not in drop:
            continue
        requirements = drop["requires"]
        if not isinstance(requirements, list):
            errors.append((f"{field}.requires", f"{label} requires must be a list"))
            continue
        for j, requirement in enumerate(requirements):
            requirement_field = f"{field}.requires[{j}]"
            if not isinstance(requirement, dict) or set(requirement) != {
                "skill",
                "tier",
            }:
                errors.append((requirement_field, f"{label} requires entries must have skill and tier"))
                continue
            if type(requirement["skill"]) is not str or requirement["skill"] not in SKILLS:
                errors.append((f"{requirement_field}.skill", f"{label} unknown skill {requirement['skill']!r}"))
            if type(requirement["tier"]) is not str or requirement["tier"] not in SKILL_TIER_ORDER:
                errors.append((f"{requirement_field}.tier", f"{label} unknown tier {requirement['tier']!r}"))
    return errors
