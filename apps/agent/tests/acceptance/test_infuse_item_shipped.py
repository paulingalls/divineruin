# proof-family: combat
"""Authored rules exercised by the infuse item harness."""

import pytest
from acceptance.infusion_harness import InfusionWalk
from acceptance.test_infuse_item import infusion_reaches_weapon_attack
from acceptance.test_infuse_item import mock_combat_agent_factory as mock_combat_agent_factory
from acceptance.test_infuse_item import walk as walk

pytestmark = pytest.mark.pack_acceptance


@pytest.mark.parametrize(
    ("walk", "bonus", "capacity"), [((4, False, 12), 1, 1), ((10, False, 12), 2, 3)], indirect=["walk"]
)
@pytest.mark.parametrize(
    "mode",
    [
        "held",
    ],
)
async def test_infusion_reaches_weapon_attack(walk: InfusionWalk, bonus: int, capacity: int, mode: str) -> None:
    await infusion_reaches_weapon_attack(walk, bonus, capacity, mode)
