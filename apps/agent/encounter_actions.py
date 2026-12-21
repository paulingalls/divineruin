"""Which resolution path an encounter-template enemy action takes.

An absent ``kind`` is "attack": every weapon row predates the field. Mark actions never roll, so
they carry no damage, damage type or applied condition. The values are mirrored in
packages/shared/src/entities/encounter.ts (constraint 7).
"""

from action_contracts import ActionContract, executable_kinds, validate_action_extensions

_MARK_FORBIDDEN_FIELDS = ("damage", "damage_type", "applies_condition")


def action_kinds(contracts: tuple[ActionContract, ...] | None = None) -> tuple[str, ...]:
    attack, *other = executable_kinds(contracts)
    return (attack, "command", "accusation", *other)


def action_kind(action: dict, *, contracts: tuple[ActionContract, ...] | None = None) -> str:
    kind = action.get("kind", "attack")
    kinds = action_kinds(contracts)
    if kind not in kinds:
        raise ValueError(f"action {action.get('name')!r} has unknown kind {kind!r}; expected one of {kinds}")
    return kind


def validate_encounter_actions(enemies: list[dict], *, contracts: tuple[ActionContract, ...] | None = None) -> None:
    """Validate authored action kinds, extensions and spell costs at combat start."""
    for enemy in enemies:
        for action in enemy.get("action_pool", []):
            kind = action_kind(action, contracts=contracts)
            validate_action_extensions(action, enemy.get("id", "action"), contracts=contracts)
            if "spell_focus_cost" in action:
                cost = action["spell_focus_cost"]
                if type(cost) is not int or cost < 0:
                    raise ValueError(
                        f"enemy {enemy.get('id')!r} {action.get('name')!r}.spell_focus_cost: expected a nonnegative integer"
                    )
            if kind not in ("command", "accusation"):
                continue
            carried = [field for field in _MARK_FORBIDDEN_FIELDS if field in action]
            if carried:
                raise ValueError(
                    f"enemy {enemy.get('id')!r} {kind} {action.get('name')!r} must not carry {carried}: "
                    "a mark action never rolls"
                )
