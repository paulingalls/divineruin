"""Admit the structure kind without importing combat runtime dependencies."""

from ability_registry import AbilityRegistration
from structure_kind import StructureKind

GIFT = "thyra_bramble_wall"


def _structure_kind() -> StructureKind:
    from thyra_bramble_wall import STRUCTURE_KIND

    return STRUCTURE_KIND


def register() -> AbilityRegistration:
    return AbilityRegistration(
        GIFT,
        structure_kind=_structure_kind,
    )
