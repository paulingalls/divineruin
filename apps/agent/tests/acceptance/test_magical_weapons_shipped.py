# proof-family: combat
"""Authored rules exercised by the magical weapons harness."""

import pytest
from acceptance.gnasher_harness import GnasherHarness
from acceptance.test_magical_weapons import DEVASTATING, STRIKE, equipped_weapon_damage
from acceptance.test_magical_weapons import fight as fight
from acceptance.test_magical_weapons import mock_combat_agent_factory as mock_combat_agent_factory

pytestmark = pytest.mark.pack_acceptance


@pytest.mark.parametrize(("kind", "raw_damage", "cost"), [("basic", 5, 0), (DEVASTATING, 9, 3), (STRIKE, 5, 1)])
@pytest.mark.parametrize(
    "held",
    [
        True,
    ],
    ids=["prepared"],
)
async def test_equipped_weapon_damage(
    fight: tuple[GnasherHarness, dict], kind: str, raw_damage: int, cost: int, held: bool
) -> None:
    await equipped_weapon_damage(fight, kind, raw_damage, cost, held)
