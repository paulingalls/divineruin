# proof-family: combat
"""Shipped content coverage for smoke bomb."""

from unittest.mock import patch

import pytest
from acceptance._capstone_helpers import _d20, _damage_die
from acceptance._enemy_opportunity_helpers import declare as declare_all
from acceptance.gnasher_harness import GnasherHarness
from acceptance.test_architect_entomb import favor
from acceptance.test_architect_fight import WORKS, pos
from acceptance.test_architect_fight import enter as enter_architect
from acceptance.test_iron_stance import ability, attack
from acceptance.test_martial_core_kit import enter
from acceptance.test_opportunity_strike import participant, reconnect
from acceptance.test_self_buff_electives import declare, defend, receipt
from acceptance.test_smoke_bomb import SMOKE
from acceptance.test_smoke_bomb import smoke_walk as smoke_walk
from acceptance.test_still_anchors import mock_combat_agent_factory as mock_combat_agent_factory

import character_spells
import combat_spatial

pytestmark = pytest.mark.pack_acceptance


@pytest.mark.parametrize("smoke_walk", [("hollow_architect", WORKS)], indirect=True)
async def test_construct_slam_leaves_cloud_at_throw_point_until_wrap(smoke_walk: GnasherHarness) -> None:
    walk = smoke_walk
    entered = await enter_architect(walk)
    rogue, ally = walk.players
    assert entered.family_records.get("architect") is not None
    foe = entered.family_records["architect"]["owner_id"]
    await declare(walk, ability(foe, "Summon Constructs"))
    with patch("architect_constructs.roll", return_value=_damage_die(2)):
        await walk.drain()
    state = await walk.reload()
    assert state.family_records.get("architect") is not None
    construct = state.family_records["architect"]["construct_ids"][0]
    defender = participant(state, rogue)
    defender.reaction_ids = ["cleric_shield_of_faith"]
    defender.has_reaction_ability = True
    combat_spatial.place(state, construct, pos(24))
    combat_spatial.place(state, foe, pos(0))
    combat_spatial.place(state, rogue, pos(5))
    spatial = combat_spatial.require_spatial(state)
    spatial["locations"]["landmark"] = pos(-50)
    spatial["zones"]["landmark_silence"] = {"kind": "silence", "center_id": "landmark", "radius_ft": 10}
    await walk.persist()

    await declare(
        walk,
        ability(rogue, SMOKE, rogue),
        defend(ally),
        attack(foe, rogue, "Construct Slam"),
        attack(construct, rogue, "Slam"),
    )
    cloud_id = receipt((await walk.command("resolve_phase", {}))["packets"], rogue)["zone_id"]
    await reconnect(walk)
    with (
        patch("check_resolution.dice_roll", return_value=_d20(19)),
        patch("check_resolution_attack.dice_roll", return_value=_damage_die(4)),
    ):
        for _ in range(5):
            enemies = await walk.command("resolve_phase", {})
            if any(packet["actor_id"] == foe for packet in enemies["packets"]):
                break
        else:
            pytest.fail(f"Construct Slam did not resolve: {enemies}")
    assert receipt(enemies["packets"], foe)["push"]["destination"] == pos(20)
    await walk.reload()
    facts = await walk.command("query_info", {"kind": "combat"})
    cloud = facts["zones"][cloud_id]
    assert cloud["center"] == pos(5)
    assert facts["positions"][rogue] == pos(20) and rogue not in cloud["members"]
    assert facts["locations"][cloud["center_id"]] == pos(5)
    before_wrap = await walk.reload()
    assert before_wrap.round_number == state.round_number
    assert before_wrap.open_window is not None
    assert before_wrap.held_actions[0]["actor_id"] == construct
    with (
        patch("check_resolution.dice_roll", return_value=_d20(1)),
        patch("check_resolution_attack.dice_roll", return_value=_damage_die(4)),
    ):
        await walk.drain()
    next_round = await walk.reload()
    assert next_round.round_number == before_wrap.round_number + 1
    facts = await walk.command("query_info", {"kind": "combat"})
    assert cloud_id not in facts["zones"] and cloud["center_id"] not in facts["locations"]
    assert not any(line.startswith("Smoke cloud") for line in facts["spoken"])
    assert facts["positions"][rogue] == pos(20)
    assert facts["locations"]["landmark"] == pos(-50)
    assert facts["zones"]["landmark_silence"]["kind"] == "silence"


async def test_held_spell_keeps_smoke_roll_after_reconnect(smoke_walk: GnasherHarness) -> None:
    walk = smoke_walk
    rogue, mage = walk.players
    await walk.pool.execute("""UPDATE players SET data = data || '{"class":"mage"}' WHERE player_id=$1""", mage)
    await character_spells.record_learned(mage, "arcane_bolt", "discovery", is_prepared=True, conn=walk.pool)
    await favor(walk)
    await enter(walk)
    state = await walk.reload()
    participant(state, rogue).initiative = 30
    foe = next(p for p in state.participants if p.creature_id == "bandit")
    foe.hp_current = foe.hp_max = 100
    combat_spatial.place(state, rogue, pos(0))
    combat_spatial.place(state, mage, pos(15))
    combat_spatial.place(state, foe.id, pos(10))
    await walk.persist()
    walk.enemies = [p.id for p in state.participants if p.type == "enemy"]
    await declare_all(walk, ability(rogue, SMOKE), ability(mage, "arcane_bolt", foe.id))
    with (
        patch("check_resolution.dice_roll", side_effect=map(_d20, [19, 15])) as rolls,
        patch("check_resolution_attack.dice_roll", return_value=_damage_die(4)) as damage,
    ):
        first = await walk.command("resolve_phase", {})
        cloud_id = receipt(first["packets"], rogue)["zone_id"]
        offer = first["fate_offer"]
        assert offer["roller_id"] == mage and offer["roll_kind"] == "attack" and offer["die"] == 15
        held = await walk.reload()
        assert participant(held, foe.id).hp_current == 100 and not damage.called
        assert held.ally_continuation is not None
        prepared = held.ally_continuation["steps"]["spell_damage"]["prepared"]
        assert prepared["d20"]["disadvantage"] is True and prepared["d20"]["advantage"] is False
        await reconnect(walk)
        result = await walk.command("resolve_phase", {})
    packets = result["packets"] + result.get("settled_fate", {}).get("packets", [])
    landed = receipt(packets, mage)["cast"]["damage_result"]
    assert landed["roll"] == offer["die"] and landed["hit"]
    damage.assert_called_once()
    assert rolls.call_count == 2
    assert participant(await walk.reload(), foe.id).hp_current == 100 - landed["damage"] < 100
    assert cloud_id in (await walk.command("query_info", {"kind": "combat"}))["zones"]
