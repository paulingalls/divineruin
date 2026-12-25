# proof-family: combat
"""Authored rules exercised by the strike riders harness."""

import pytest
from acceptance.gnasher_harness import GnasherHarness
from acceptance.test_strike_riders import mock_combat_agent_factory as mock_combat_agent_factory
from acceptance.test_strike_riders import persisted_slow_limits_player_move
from acceptance.test_strike_riders import rogue as rogue

pytestmark = pytest.mark.pack_acceptance


@pytest.mark.parametrize(
    "leaves_reach",
    [
        True,
    ],
)
async def test_persisted_slow_limits_player_move(rogue: GnasherHarness, leaves_reach: bool) -> None:
    await persisted_slow_limits_player_move(rogue, leaves_reach)
