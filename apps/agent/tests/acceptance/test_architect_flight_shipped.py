# proof-family: combat
"""Authored rules exercised by the creature flight harness."""

import pytest
from acceptance.test_creature_flight import enter_fight as enter_fight
from acceptance.test_creature_flight import mock_combat_agent_factory as mock_combat_agent_factory
from acceptance.test_creature_flight import thunderbird_melee_approach

pytestmark = pytest.mark.pack_acceptance


@pytest.mark.parametrize(
    "separation,ceiling,mode,moved,spent,hit,crippled",
    [
        (95, "beyond", "flying", 80, 80, False, False),
        (60, "across", "ground", 10, 20, False, False),
        (60, "across", "ground", 5, 10, False, True),
    ],
)
async def test_thunderbird_melee_approach(enter_fight, separation, ceiling, mode, moved, spent, hit, crippled):
    await thunderbird_melee_approach(enter_fight, separation, ceiling, mode, moved, spent, hit, crippled)
