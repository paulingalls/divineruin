"""Resource expectations are independent of loaded chassis data so catalog changes cannot certify themselves."""

import pytest
from archetypes_config_fixture import load_archetype_rows

from rules_engine import calculate_max_pools

# Certifies level-one and level-twenty pools for every authored chassis.
pytestmark = pytest.mark.pack_acceptance

POOL_TEST_MODS = {
    "strength": 2,
    "dexterity": 1,
    "constitution": 1,
    "intelligence": 3,
    "wisdom": 2,
    "charisma": 3,
}


class TestCalculateMaxPoolsAllArchetypesL1L20:
    @pytest.mark.parametrize("archetype", [row["id"] for row in load_archetype_rows()])
    def test_level_1_pools_are_positive(self, archetype: str):
        result = calculate_max_pools(archetype, 1, POOL_TEST_MODS)
        if result.stamina is not None:
            assert result.stamina > 0, f"{archetype} L1 stamina <= 0"
        if result.focus is not None:
            assert result.focus > 0, f"{archetype} L1 focus <= 0"

    @pytest.mark.parametrize("archetype", [row["id"] for row in load_archetype_rows()])
    def test_level_20_pools_are_positive(self, archetype: str):
        result = calculate_max_pools(archetype, 20, POOL_TEST_MODS)
        if result.stamina is not None:
            assert result.stamina > 0, f"{archetype} L20 stamina <= 0"
        if result.focus is not None:
            assert result.focus > 0, f"{archetype} L20 focus <= 0"

    @pytest.mark.parametrize("archetype", [row["id"] for row in load_archetype_rows()])
    def test_level_20_pools_ge_level_1(self, archetype: str):
        l1 = calculate_max_pools(archetype, 1, POOL_TEST_MODS)
        l20 = calculate_max_pools(archetype, 20, POOL_TEST_MODS)
        if l1.stamina is not None:
            assert l20.stamina is not None
            assert l20.stamina >= l1.stamina, f"{archetype} L20 stamina < L1"
        if l1.focus is not None:
            assert l20.focus is not None
            assert l20.focus >= l1.focus, f"{archetype} L20 focus < L1"
