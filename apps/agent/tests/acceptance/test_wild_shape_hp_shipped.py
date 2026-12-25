# proof-family: combat
"""Shipped content coverage for wild shape hp."""

from types import SimpleNamespace

import pytest
from acceptance._wild_shape_harness import updates
from acceptance._wild_shape_hp_helpers import fight as fight
from acceptance._wild_shape_hp_helpers import (
    land,
    saved_pools,
)
from acceptance.gnasher_harness import GnasherHarness
from acceptance.test_opportunity_strike import participant
from acceptance.test_wild_shape import mock_combat_agent_factory as mock_combat_agent_factory

pytestmark = pytest.mark.pack_acceptance


@pytest.mark.parametrize("fight", ["phase:thyra"], indirect=True)
async def test_thyra_temp_hp_precedes_beast_hp(fight: GnasherHarness, monkeypatch: pytest.MonkeyPatch) -> None:
    assert await saved_pools(fight) == (30, 5, 11)
    receipt = await land(fight, monkeypatch, 8)
    assert await saved_pools(fight) == (30, 0, 8)
    assert (receipt["temp_hp_absorbed"], receipt["beast_hp_absorbed"]) == (5, 3)


@pytest.mark.parametrize("fight", ["phase:verdict"], indirect=True)
async def test_just_verdict_keeps_form_drop_cue(fight: GnasherHarness, monkeypatch: pytest.MonkeyPatch) -> None:
    pid = fight.players[0]
    actor = participant(await fight.reload(), pid)
    assert "wild_shape" in actor.ability_states
    actor.ability_states["wild_shape"]["hp_current"] = 4
    await fight.persist()
    monkeypatch.setattr("valdris_verdict.dice.roll", lambda notation: SimpleNamespace(total=7, notation=notation))
    receipt = await fight.command("activate", {"id": "valdris_the_scales_verdict", "target_id": "bandit_1"})
    assert receipt["verdict"] == "just"
    assert await saved_pools(fight) == (27, 0, None)
    assert "form dropped" in receipt["dm_cue"]
    assert any(event.get("wild_shape_ended") == receipt["wild_shape_ended"] for event in updates(fight))
