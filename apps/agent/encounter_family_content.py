"""Seed and runtime admission for the encounter family selector."""

from collections.abc import Mapping
from typing import cast

from world_schema import ContentSchemaError, validate_world_row


def parse_encounter_families(row: object) -> dict[str, str]:
    validate_world_row("encounter_families", "encounter_families.json", "encounter_families", row)
    return cast(dict[str, str], row)


def resolve_family_owners(mapping: Mapping[str, str], creatures: Mapping[str, dict]) -> dict[str, str]:
    candidates: dict[str, list[str]] = {key: [] for key in mapping}
    for creature_id, row in creatures.items():
        if "encounter_family" not in row:
            continue
        family = row["encounter_family"]
        if not isinstance(family, str) or family not in candidates:
            raise ContentSchemaError(
                f"creatures.json: {creature_id}: /encounter_family: unknown encounter_families reference {family!r}"
            )
        candidates[family].append(creature_id)
    owners = {}
    for family, ids in candidates.items():
        if len(ids) != 1:
            raise ContentSchemaError(f"encounter family {family!r} requires one owner, found {sorted(ids)!r}")
        owners[family] = ids[0]
    return owners


def resolve_family_templates(owners: Mapping[str, str], templates: Mapping[str, dict]) -> dict[str, tuple[str, ...]]:
    families = {owner: family for family, owner in owners.items()}
    bindings: dict[str, set[str]] = {key: set() for key in owners}
    for template_id, row in templates.items():
        for enemy in row["enemies"]:
            if (family := families.get(enemy["creature_id"])) is not None:
                bindings[family].add(template_id)
    for family, ids in bindings.items():
        if len(ids) > 1:
            raise ContentSchemaError(f"encounter family {family!r} has multiple templates: {sorted(ids)!r}")
    return {key: tuple(ids) for key, ids in bindings.items()}
