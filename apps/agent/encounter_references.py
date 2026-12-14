"""Authored encounter references shared by seed preflight and combat entry."""

from collections.abc import Callable, Collection

from encounter_testimony import Testimony
from world_schema import validate_world_row


def validate_encounter_references(
    encounter: dict,
    creature_ids: Collection[str] | None = None,
    *,
    named_owner_ids: Collection[str],
    npc_ids: Collection[str] | None = None,
) -> Testimony | None:
    def reject(field: str, message: str) -> None:
        raise ValueError(message)

    identity = str(encounter.get("id")) if isinstance(encounter, dict) else "<row>"
    validate_world_row("encounter_template", "encounter_templates.json", identity, encounter, definition="references")
    return _validate(encounter, creature_ids, named_owner_ids, npc_ids, reject)


def encounter_reference_errors(
    encounter: dict,
    creature_ids: Collection[str] | None,
    *,
    named_owner_ids: Collection[str],
    npc_ids: Collection[str] | None,
) -> list[tuple[str, str]]:
    errors: list[tuple[str, str]] = []

    def record(field: str, message: str) -> None:
        errors.append((field, message))

    try:
        _validate(encounter, creature_ids, named_owner_ids, npc_ids, record)
    except ValueError as error:
        errors.append(("definition", str(error)))
    return errors


def _validate(
    encounter: dict,
    creature_ids: Collection[str] | None,
    named_owner_ids: Collection[str],
    npc_ids: Collection[str] | None,
    reject: Callable[[str, str], None],
) -> Testimony | None:
    label = f"encounter {encounter.get('id')!r}"
    enemies = encounter["enemies"]
    seen = set()
    for index, enemy in enumerate(enemies):
        context = f"{label} enemy {enemy['id']!r}"
        if enemy["id"] in seen:
            raise ValueError(f"{context}: duplicate id")
        seen.add(enemy["id"])
        if enemy["role"] == "named" and enemy["creature_id"] not in named_owner_ids:
            raise ValueError(f"{context}: unsupported role {enemy['role']!r}")
        if creature_ids is not None and enemy["creature_id"] not in creature_ids:
            reject(f"enemies[{index}].creature_id", f"{context}: unknown creature_id {enemy['creature_id']!r}")

    testimony = Testimony(encounter["witness"], list(encounter["accused"])) if "witness" in encounter else None
    if testimony is not None:
        if npc_ids is not None and testimony.witness not in npc_ids:
            reject("witness", f"{label}: unknown witness {testimony.witness!r}")
        for index, enemy_id in enumerate(testimony.accused):
            if enemy_id not in seen:
                reject(f"accused[{index}]", f"{label}: unknown accused enemy id {enemy_id!r}")

    if any(enemy["creature_id"] in named_owner_ids for enemy in enemies) and len(enemies) != 1:
        raise ValueError(f"{label}: a Named integration is solitary and must have one damage/reward owner")

    return testimony
