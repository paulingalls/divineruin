# proof-family: combat
"""Shipped content coverage for combat wall lines."""

import pytest
from acceptance._spatial_helpers import spatial_entry as spatial_entry
from acceptance.test_combat_wall_lines import enemy_direct_attack_or_condition_uses_the_same_line

pytestmark = pytest.mark.pack_acceptance


@pytest.mark.parametrize(
    ("encounter", "enemy", "action"),
    [
        ("hollow_choir", "choir_zone", "Dissonant Chord"),
        ("hollow_choir", "choir_zone", "Stolen Melody"),
        ("hollow_choir", "choir_zone", "Silence Void"),
    ],
)
async def test_enemy_direct_attack_or_condition_uses_the_same_line(spatial_entry, encounter, enemy, action) -> None:
    await enemy_direct_attack_or_condition_uses_the_same_line(spatial_entry, encounter, enemy, action)
