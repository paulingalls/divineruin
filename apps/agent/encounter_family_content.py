"""Seed and runtime admission for the encounter family selector."""

from collections.abc import Collection, Iterator, Mapping
from typing import cast

from world_schema import validate_world_row


def parse_encounter_families(row: object) -> dict[str, str]:
    validate_world_row("encounter_families", "encounter_families.json", "encounter_families", row)
    return cast(dict[str, str], row)


def unknown_families(creatures: Mapping[str, dict], families: Collection[str]) -> Iterator[tuple[str, str]]:
    for creature_id, row in creatures.items():
        if "encounter_family" in row:
            family = row["encounter_family"]
            if not isinstance(family, str) or family not in families:
                yield creature_id, f"unknown encounter_families reference {family!r}"
