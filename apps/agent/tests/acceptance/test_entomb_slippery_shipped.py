# proof-family: combat
"""Shipped content coverage for slippery restrain."""

from types import SimpleNamespace
from unittest.mock import patch

import pytest
from acceptance._capstone_helpers import _d20
from acceptance.test_slippery_restrain import Fight, advance, chamber_for, declare, fresh_session, stamina, strike
from acceptance.test_slippery_restrain import fight as fight
from acceptance.test_slippery_restrain import mock_combat_agent_factory as mock_combat_agent_factory

from conditions import apply_condition

pytestmark = pytest.mark.pack_acceptance


@pytest.mark.parametrize(
    "fight,ability_id,take",
    [
        pytest.param(("rogue", "Entomb"), "rogue_slippery", True, id="rogue-takes"),
        pytest.param(("spy", "Entomb"), "spy_slippery", True, id="spy-takes"),
        pytest.param(("rogue", "Entomb"), "rogue_slippery", False, id="rogue-declines"),
    ],
    indirect=["fight"],
)
async def test_entomb_slippery(fight: Fight, ability_id: str, take: bool) -> None:
    harness, owner, victim, action = fight
    state = await harness.reload()
    player = state.get_participant(victim)
    assert player is not None
    player.conditions = apply_condition(player.conditions, "prone", source="earlier fall", duration=None)
    (prior_condition,) = player.conditions
    await harness.persist()
    before_stamina = await stamina(victim)
    await declare(harness, owner, victim, action)

    with (
        patch("check_resolution.dice_roll", return_value=_d20(1)) as save,
        patch("combat_recharge.roll", return_value=SimpleNamespace(total=5)),
    ):
        packets, window = await advance(harness, expect_condition_window=True)
        assert window is not None
        assert (window["action"], window["actor_id"], window["target_id"]) == (action, owner, victim)
        assert window["stage"] == "post_roll" and window["triggers"] == ["on_condition_imposed"]
        assert {(r["actor_id"], r["id"]) for r in window["reactions"]} == {(victim, ability_id)}
        assert not any(p.get("chamber_id") for p in packets)
        state = await harness.reload()
        chamber = chamber_for(state, victim)
        held_seq = state.held_actions[0]["seq"]
        architect = state.get_participant(owner)
        assert architect is not None and architect.action_ledger["entomb"]["remaining"] == 0
        await fresh_session(harness)
        if take:
            await harness.command("activate", {"id": ability_id})
            assert await stamina(victim) == before_stamina - 3
            state = await harness.reload()
            assert state.reactions_available[victim] == {
                "spent": True,
                "ability_id": ability_id,
                "held_seq": held_seq,
                "window_id": window["window_id"],
                "stage": "post_roll",
            }
            await fresh_session(harness)
        else:
            assert await stamina(victim) == before_stamina
        packets, _ = await advance(harness, expect_condition_window=False)

    save.assert_called_once()
    (cast,) = [p for p in packets if p["actor_id"] == owner]
    assert (cast["target_id"], cast["chamber_id"], cast["save_success"]) == (victim, chamber, False)
    assert cast["condition_inflicted"] == "restrained"
    state = await harness.reload()
    architect = state.get_participant(owner)
    player = state.get_participant(victim)
    assert architect is not None and architect.action_ledger["entomb"]["remaining"] == 0
    assert player is not None and prior_condition in player.conditions
    reactions = [p for p in packets if p.get("declaration_type") == "reaction"]
    next_strike = {"declarations": [strike(owner, victim, "Geometry Strike")]}
    if take:
        (receipt,) = reactions
        assert (receipt["ability_id"], receipt["actor_id"], receipt["against_actor_id"], receipt["window_id"]) == (
            ability_id,
            victim,
            owner,
            window["window_id"],
        )
        assert (receipt["mechanical_effect"], receipt["chamber_id"]) == ("restraint_escaped", chamber)
        assert packets.index(receipt) < packets.index(cast)
        assert state.spatial is not None and not state.spatial["chambers"]
        assert player.conditions == [prior_condition]
        wall = state.get_participant(chamber)
        assert wall is not None and wall.hp_current == 0 and wall.is_dead
        facts = await harness.command("query_info", {"kind": "combat"})
        assert "chambers" not in facts and chamber not in facts["positions"]
        await harness.command("declare_phase", next_strike)
    else:
        assert reactions == [] and chamber_for(state, victim) == chamber
        assert await stamina(victim) == before_stamina
        assert "chamber" in await harness.command("declare_phase", next_strike, error=True)
