# proof-family: combat
"""Shipped content coverage for iron stance."""

from unittest.mock import patch

import pytest
from acceptance._capstone_helpers import _d20, _damage_die
from acceptance.gnasher_harness import GnasherHarness
from acceptance.test_architect_fight import WORKS, pos
from acceptance.test_architect_fight import enter as enter_architect
from acceptance.test_iron_stance import ability, attack, declare, stance
from acceptance.test_iron_stance import walk as walk
from acceptance.test_martial_core_kit import enter
from acceptance.test_opportunity_strike import participant
from acceptance.test_self_buff_electives import condition_types, defend, receipt
from acceptance.test_still_anchors import enter as enter_still
from acceptance.test_still_anchors import fresh_session, search_round, strike
from acceptance.test_still_anchors import mock_combat_agent_factory as mock_combat_agent_factory

import combat_spatial
from combat_structures import add_wall

pytestmark = pytest.mark.pack_acceptance


@pytest.mark.parametrize("walk", [("hollow_architect", WORKS)], indirect=True)
async def test_slam_cannot_move_reloaded_warrior(walk: GnasherHarness) -> None:
    state = await enter_architect(walk)
    actor = walk.players[0]
    assert state.family_records.get("architect") is not None
    foe = state.family_records["architect"]["owner_id"]
    combat_spatial.place(state, foe, pos(0))
    combat_spatial.place(state, actor, pos(5))
    add_wall(state, "wall", "Wall", pos(10, -2), pos(10, 2))
    await walk.persist()
    await declare(walk, stance(actor), attack(foe, actor, "Construct Slam"))
    assert receipt((await walk.command("resolve_phase", {}))["packets"], actor)["condition_applied"] == "iron_stance"
    await fresh_session(walk, await walk.reload())
    with (
        patch("check_resolution.dice_roll", return_value=_d20(19)),
        patch("check_resolution_attack.dice_roll", side_effect=map(_damage_die, [7, 5])),
        patch("architect_actions.dice.roll", side_effect=AssertionError("blocked push rolled collision damage")),
    ):
        result = receipt(await walk.drain(), foe)
    assert result["push"] == {
        "distance_ft": 0,
        "destination": pos(5),
        "wall_id": None,
        "movement_blocked": "Iron Stance",
    }
    assert result["damage"] == 5
    state = await walk.reload()
    assert combat_spatial.require_spatial(state)["positions"][actor] == pos(5)
    assert participant(state, actor).hp_current == 95


@pytest.mark.parametrize("walk", [("hollow_still", "ashmark_still")], indirect=True)
async def test_still_ejection_cannot_move_stanced_warrior(walk: GnasherHarness) -> None:
    response, state = await enter_still(walk)
    actor = walk.players[0]
    assert state.family_records.get("still") is not None
    owner = state.family_records["still"]["owner_id"]
    anchor = state.family_records["still"]["anchor_ids"][0]
    await search_round(walk, response["still"]["search_actions"][0])
    state = await walk.reload()
    start = combat_spatial.require_spatial(state)["positions"][anchor]
    combat_spatial.place(state, actor, start)
    await walk.persist()
    await declare(walk, {"actor_id": actor, **strike(anchor)})
    with (
        patch("check_resolution.dice_roll", return_value=_d20(1)),
        patch("combat_recharge.roll", return_value=_damage_die(6)),
    ):
        await walk.drain()
    still = (await walk.reload()).family_records["still"]
    assert still is not None and still["pending_rejection"]["anchor_id"] == anchor
    await declare(walk, stance(actor), ability(owner, "Rejection"))
    with patch("check_resolution.dice_roll", return_value=_d20(2)) as rolls:
        packets = await walk.drain()
    target = next(row for row in receipt(packets, owner)["targets"] if row["target_id"] == actor)
    assert rolls.call_count >= 2
    assert not target["save_success"]
    assert target["movement_blocked"] == "Iron Stance"
    assert combat_spatial.require_spatial(await walk.reload())["positions"][actor] == target["destination"] == start


@pytest.mark.parametrize("stance_used", [True, False])
@pytest.mark.parametrize("walk", [("hollow_choir", "greyvale_wilderness_north")], indirect=True)
async def test_choir_approach_runs_before_stance_expires(walk: GnasherHarness, stance_used: bool) -> None:
    await enter(walk)
    actor = walk.players[0]
    state = await walk.reload()
    foe = next(p.id for p in state.participants if p.creature_id == "hollow_choir")
    start = combat_spatial.require_spatial(state)["positions"][actor]
    await declare(walk, stance(actor) if stance_used else defend(actor), ability(foe, "Stolen Melody", actor))
    with patch("check_resolution.dice_roll", return_value=_d20(2)):
        await walk.drain()
    player = participant(await walk.reload(), actor)
    assert any(c["type"] == "charmed" and c.get("choir_melody") for c in player.conditions)
    await declare(walk, defend(actor))
    with patch("check_resolution.dice_roll", return_value=_d20(2)):
        packet = receipt(await walk.drain(), actor)
    state = await walk.reload()
    end = combat_spatial.require_spatial(state)["positions"][actor]
    assert packet["ac_bonus"] == 2
    if stance_used:
        assert end == start
        assert packet["turn_start_effects"] == [
            {
                "effect": "choir_approach",
                "actor_id": actor,
                "resolved": True,
                "forced_movement": True,
                "moved_ft": 0,
                "destination": start,
                "movement_blocked": "Iron Stance",
            }
        ]
    else:
        assert end != start
        assert all(effect["effect"] != "choir_approach" for effect in packet.get("turn_start_effects", []))
    assert "iron_stance" not in await condition_types(walk, actor)
