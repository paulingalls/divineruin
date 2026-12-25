# proof-family: combat
"""Shipped content coverage for vanish guards."""

from unittest.mock import patch

import pytest
from acceptance._capstone_helpers import _d20, _damage_die
from acceptance.gnasher_harness import GnasherHarness
from acceptance.test_architect_fight import WORKS, pos
from acceptance.test_architect_fight import enter as enter_architect
from acceptance.test_architect_legendary import spend
from acceptance.test_martial_core_kit import weapon_attack
from acceptance.test_self_buff_electives import bandit_attack, declare, enter_bandit_fight, receipt
from acceptance.test_still_actions import reveal_and_wake
from acceptance.test_still_anchors import fresh_session
from acceptance.test_still_anchors import mock_combat_agent_factory as mock_combat_agent_factory
from acceptance.test_taunt import fight as fight
from acceptance.test_vanish import refuse
from acceptance.test_vanish import walk as walk
from acceptance.test_vanish_guards import veil
from weapon_fixtures import DAGGER

import architect_actions
import combat_spatial
import db_queries
from spell_voice_rules import is_silenced

pytestmark = pytest.mark.pack_acceptance


async def test_shadow_veil_blocks_geometry_strike(walk: GnasherHarness) -> None:
    rogue, _ = walk.players
    walk.sd.location_id = WORKS
    state = await enter_architect(walk)
    assert state.family_records.get("architect") is not None
    owner = state.family_records["architect"]["owner_id"]
    architect = state.get_participant(owner)
    assert architect is not None
    combat_spatial.place(state, rogue, pos(15, 5))
    await walk.persist()
    geometry = next(a for a in architect.action_pool if a["name"] == "Geometry Strike")
    assert architect_actions.geometry_auto_hit(state, owner, geometry, rogue, None)
    await veil(walk)
    strike = {**weapon_attack(owner, rogue, ""), "action": "Geometry Strike"}
    await refuse(walk, strike, rogue)
    before = await walk.snapshot()
    error = await spend(walk, owner, "Geometry Strike", target=rogue, error=True)
    assert "concealed" in error and rogue in error
    assert await walk.snapshot() == before


async def test_shadow_veil_blocks_serenitys_auto_hit(walk: GnasherHarness) -> None:
    rogue, _ = walk.players
    walk.sd.location_id = "ashmark_still"
    state = await reveal_and_wake(walk, count=2, action=DAGGER["name"])
    owner = state.family_records["still"]["owner_id"]
    combat_spatial.place(state, rogue, combat_spatial.position(state.spatial, owner))
    await walk.persist()
    await veil(walk)
    await refuse(walk, {**weapon_attack(owner, rogue, ""), "action": "Serenity's Touch"}, rogue)


async def test_shadow_veil_blocks_single_target_saves_but_not_choir_silence(walk: GnasherHarness) -> None:
    rogue, ally = walk.players
    opened = await walk.command("enter_mode", {"mode": "combat", "encounter_id": "hollow_choir"})
    search = next(a for a in opened["choir"]["search_actions"] if a["skill"] == "arcana")
    await declare(walk, {"actor_id": rogue, "kind": "interact", "action": search["action"]})
    with patch("check_resolution.dice_roll", return_value=_d20(20)):
        await walk.drain()
    state = await walk.reload()
    assert state.family_records.get("choir") is not None
    owner = state.family_records["choir"]["owner_id"]
    choir = state.get_participant(owner)
    assert choir is not None and any(a["name"] == "Stolen Melody" for a in choir.action_pool)
    origin = combat_spatial.position(state.spatial, owner)
    for actor in (rogue, ally):
        combat_spatial.place(state, actor, {**origin, "x": origin["x"] + 10})
    await walk.persist()
    await veil(walk)
    melody = {
        "kind": "ability",
        "actor_id": owner,
        "action": "Stolen Melody",
        "targets": [rogue],
        "argument_type": "",
    }
    await refuse(walk, melody, rogue)
    silence = {**melody, "action": "Silence Void", "targets": [ally]}
    await declare(walk, silence)
    await walk.drain()
    state = await walk.reload()
    assert is_silenced(state, rogue) and is_silenced(state, ally)


@pytest.mark.parametrize("hold", ["post_roll", "fate"])
async def test_shadow_veil_keeps_a_strike_whose_d20_is_committed(walk: GnasherHarness, hold: str) -> None:
    rogue = walk.players[0]
    if hold == "fate":
        await walk.pool.execute(
            """UPDATE players SET data = data || '{"divine_favor":{"patron":"kismet","level":40,"max":100}}'
            WHERE player_id = $1""",
            rogue,
        )
    foe = await enter_bandit_fight(walk)
    await declare(walk, await bandit_attack(walk, foe, rogue))
    with (
        patch("check_resolution.dice_roll", return_value=_d20(18)) as rolls,
        patch("check_resolution_attack.dice_roll", return_value=_damage_die(4)),
    ):
        for _ in range(3):
            paused = await walk.command("resolve_phase", {})
            if "fate_offer" in paused or (paused["next"]["waiting_on"] or {}).get("stage") == "post_roll":
                break
        if hold == "fate":
            assert paused["fate_offer"]["roller_id"] == foe
        else:
            waiting = paused["next"]["waiting_on"]
            assert any(r["actor_id"] == rogue and r["id"] == "rogue_uncanny_dodge" for r in waiting["reactions"])
        rolls.assert_called_once()
        # A live offer settles before any other tool runs; a reload drops it but keeps the held d20.
        await fresh_session(walk, await walk.reload())
        await veil(walk)
        await fresh_session(walk, await walk.reload())
        packets = await walk.drain()
    rolls.assert_called_once()
    result = receipt(packets, foe)
    assert result["resolved"] and result["hit"] and result["damage"] > 0
    row = await db_queries.get_player(rogue)
    assert row is not None and row["hp"]["current"] == 100 - result["damage"]
