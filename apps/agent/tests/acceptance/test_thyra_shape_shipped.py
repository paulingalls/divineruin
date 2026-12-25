# proof-family: combat
"""Shipped content coverage for wild shape guards."""

import pytest
from acceptance._wild_shape_harness import ABILITY, SPELL, declare, enter, prepare
from acceptance.gnasher_harness import GnasherHarness
from acceptance.test_wild_shape import mock_combat_agent_factory as mock_combat_agent_factory
from acceptance.test_wild_shape import (
    walk as walk,
)
from acceptance.test_wild_shape_guards import follow_thyra

import ability_persistence

pytestmark = pytest.mark.pack_acceptance


@pytest.mark.parametrize("archetype", ["druid", "warden"])
@pytest.mark.parametrize("reason", ["focus", "stamina", "already in"])
async def test_ineligible_caster(walk: GnasherHarness, archetype: str, reason: str) -> None:
    pid = await prepare(
        walk,
        archetype,
        level=20 if archetype == "warden" and reason == "already in" else 5,
        focus=3 if reason == "focus" else 4,
        stamina=2 if reason == "stamina" else 3,
    )
    await follow_thyra(walk, pid)
    await enter(walk)
    action = ABILITY if archetype == "druid" else SPELL
    form = "grey_wolf" if archetype == "druid" else "steppe_bison"
    if reason == "already in":
        await declare(walk, action, form)
        await walk.drain()
        await ability_persistence.update_player_resources(pid, focus=4, stamina=3, conn=walk.pool)
    before, players = await walk.snapshot()
    if reason == "already in":
        message = await declare(walk, action, "wild_boar", error=True)
    else:
        await declare(walk, action, form)
        message = await walk.command("resolve_phase", {}, error=True)
    after, actual_players = await walk.snapshot()
    assert actual_players == players
    assert after["participants"] == before["participants"]
    assert reason in message.lower()
