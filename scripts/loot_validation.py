"""Authored loot-table checks the seeder runs before a reseed commits."""

import random
from collections.abc import Collection

from dice import roll
from rules_engine import SKILL_TIER_ORDER, SKILLS
from world_schema import row_errors


class _MinimumRoll(random.Random):
    def randint(self, a: int, b: int) -> int:
        return a


def loot_table_errors(table: dict, faction_ids: Collection[str] | None) -> list[tuple[str, str]]:
    if problems := row_errors("loot_tables", table):
        return [(field, message) for field, _, message in (problem.partition(": ") for problem in problems)]
    table_id = table["id"]
    errors: list[tuple[str, str]] = []
    for i, drop in enumerate(table["drops"]):
        field = f"drops[{i}]"
        label = f"Loot table '{table_id}' drop '{drop['item_id']}'"
        quantity = drop["quantity"]
        if isinstance(quantity, str):
            try:
                if roll(quantity, rng=_MinimumRoll()).total < 1:
                    errors.append(
                        (
                            f"{field}.quantity",
                            f"{label} quantity must have a positive minimum",
                        )
                    )
            except ValueError:
                errors.append(
                    (
                        f"{field}.quantity",
                        f"{label} quantity must be valid dice notation",
                    )
                )
        faction = drop.get("stolen_from")
        if faction and faction_ids is not None and faction not in faction_ids:
            errors.append(
                (
                    f"{field}.stolen_from",
                    f'{label} stolen_from must be "" or a known faction id',
                )
            )
        for j, requirement in enumerate(drop.get("requires", [])):
            requirement_field = f"{field}.requires[{j}]"
            if requirement["skill"] not in SKILLS:
                errors.append(
                    (
                        f"{requirement_field}.skill",
                        f"{label} unknown skill {requirement['skill']!r}",
                    )
                )
            if requirement["tier"] not in SKILL_TIER_ORDER:
                errors.append(
                    (
                        f"{requirement_field}.tier",
                        f"{label} unknown tier {requirement['tier']!r}",
                    )
                )
    return errors
