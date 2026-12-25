# proof-family: combat
"""Shipped content coverage for counter reactions guards."""

from unittest.mock import patch

import pytest
from acceptance.counter_reactions_harness import (
    SIDESTEP,
    counter_fight,
    react,
    window_for,
)
from acceptance.defensive_reactions_harness import action_packet, declare_attacks
from acceptance.test_architect_entomb import favor
from acceptance.test_architect_fight import pos
from acceptance.test_guardian_intercept import SWORD
from acceptance.test_still_anchors import mock_combat_agent_factory as mock_combat_agent_factory

from check_resolution import D20Roll

pytestmark = pytest.mark.pack_acceptance


async def test_escaped_sidestep_skips_fate_offer(reset_db_pool):
    async with counter_fight(SIDESTEP) as fight:
        reactor = fight.players[0]
        enemy = fight.enemies[0]
        await declare_attacks(fight, reactor, enemy)
        with patch.object(D20Roll, "roll", lambda self, _rng=None: self.evaluate(15)):
            await window_for(fight, SIDESTEP, [])
            await react(fight, SIDESTEP, destination=pos(10))
            await favor(fight)
            result = await fight.command("resolve_phase", {})
        assert not result.get("fate_offer")
        assert not action_packet(result["packets"], enemy, SWORD)["hit"]
