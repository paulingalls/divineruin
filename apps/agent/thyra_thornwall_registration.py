"""Admit the structure kind without importing combat runtime dependencies."""

from ability_registry import AbilityRegistration
from structure_kind import StructureKind


def _structure_kind() -> StructureKind:
    from thyra_thornwall import STRUCTURE_KIND

    return STRUCTURE_KIND


def register() -> AbilityRegistration:
    return AbilityRegistration(
        "thyra_thornwall",
        structure_kind=_structure_kind,
        legacy_participant_keys={"thornwall_damage_round": "100"},
        legacy_combat_keys={
            "thornwall_id": "100",
            "thornwall_blocked": "100",
            "thornwall_damage": "100",
            "thornwall_move": "100",
        },
    )
