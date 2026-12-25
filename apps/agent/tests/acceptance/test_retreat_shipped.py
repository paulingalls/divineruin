# proof-family: combat
"""Shipped content coverage for retreat."""

import pytest
from acceptance._enemy_opportunity_helpers import declare, resolve_allies
from acceptance._enemy_opportunity_helpers import fight as fight
from acceptance.gnasher_harness import GnasherHarness
from acceptance.test_architect_fight import pos
from acceptance.test_opportunity_strike import participant
from acceptance.test_retreat import SINGLE, retreat
from acceptance.test_still_anchors import mock_combat_agent_factory as mock_combat_agent_factory

from combat_spatial import require_spatial

pytestmark = pytest.mark.pack_acceptance


@pytest.mark.parametrize("fight", [SINGLE], indirect=True)
async def test_choir_pull_consumes_the_retreat(fight: GnasherHarness) -> None:
    mover = fight.players[0]
    participant(await fight.reload(), mover).conditions = [
        {"type": "charmed", "choir_melody": True, "source": "bandit"}
    ]
    await fight.persist()
    await declare(fight, retreat(mover))
    (result,) = (packet for packet in await resolve_allies(fight) if packet["actor_id"] == mover)
    assert result["forced_movement"]
    assert require_spatial(await fight.reload())["positions"][mover] == result["destination"] == pos(0)
