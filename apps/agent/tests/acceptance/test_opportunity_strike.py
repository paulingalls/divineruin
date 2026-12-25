# proof-family: combat
from unittest.mock import patch

import pytest
from acceptance._capstone_helpers import _d20, _damage_die
from acceptance._opportunity_strike_fixtures import MOVER as MOVER
from acceptance._opportunity_strike_fixtures import STRIKE as STRIKE
from acceptance._opportunity_strike_fixtures import activate_as as activate_as
from acceptance._opportunity_strike_fixtures import advance_to_departure as advance_to_departure
from acceptance._opportunity_strike_fixtures import declare_attack as declare_attack
from acceptance._opportunity_strike_fixtures import fight as fight
from acceptance._opportunity_strike_fixtures import participant as participant
from acceptance._opportunity_strike_fixtures import reconnect as reconnect
from acceptance._opportunity_strike_fixtures import stamina as stamina
from acceptance.combat_harness_helpers import mock_combat_agent_factory as mock_combat_agent_factory
from acceptance.combat_harness_helpers import pos
from acceptance.gnasher_harness import GnasherHarness

import combat_wrap
from combat_spatial import require_spatial
from encounter_facts import party_victims


@pytest.mark.parametrize("strike", ["hit", "miss", "decline", "drop"])
async def test_departure_and_strike(fight: GnasherHarness, strike: str) -> None:
    warrior, target = fight.players
    state = await fight.reload()
    if strike == "drop":
        participant(state, MOVER).hp_current = 1
        await fight.persist()
    with (
        patch("check_resolution.dice_roll", side_effect=[_d20(1 if strike == "miss" else 15), _d20(18)]) as rolls,
        patch("check_resolution_attack.dice_roll", return_value=_damage_die(4)) as damage,
    ):
        result = await advance_to_departure(fight)
        waiting = result["next"]["waiting_on"]
        assert waiting and waiting["stage"] == "movement" and waiting["triggers"] == ["on_enemy_move"]
        assert [(entry["actor_id"], entry["id"]) for entry in waiting["reactions"]] == [(warrior, STRIKE)]
        state = await fight.reload()
        assert require_spatial(state)["positions"][MOVER] == pos(5)
        assert state.held_actions[0]["opportunity_approach"]["endpoint"] == pos(20)
        assert state.held_actions[0]["roll"] is None
        assert party_victims(state, MOVER) == []
        rolls.assert_not_called()
        movement = next(packet for packet in result["packets"] if packet["actor_id"] == MOVER)
        assert movement["attack_pending"] and movement["moved_ft"] == 2

        if strike == "hit":
            await reconnect(fight)
            assert combat_wrap.next_envelope(await fight.reload())["waiting_on"] == waiting
        before = await stamina(warrior)
        if strike != "decline":
            await fight.command("activate", {"id": waiting["reactions"][0]["id"]})
            saved = await fight.reload()
            spend = saved.reactions_available[warrior]
            assert spend["window_id"] == waiting["window_id"] and spend["held_seq"] == saved.held_actions[0]["seq"]
            assert "already spent" in await fight.command("activate", {"id": STRIKE}, error=True)
            if strike == "hit":
                await reconnect(fight)
        assert await stamina(warrior) == before - (strike != "decline")
        result = await fight.command("resolve_phase", {})
        state = await fight.reload()
        reactions = [packet for packet in result["packets"] if packet.get("reaction") == STRIKE]
        assert require_spatial(state)["positions"][warrior] == pos(0)
        # The mover counts only once its own attack rolls.
        assert party_victims(state, MOVER) == ([] if strike == "drop" else [target])
        if strike == "decline":
            assert not reactions and MOVER not in state.encounter_facts["attacked"]
        else:
            (reaction,) = reactions
            assert reaction["actor_id"] == warrior and reaction["target_id"] == MOVER
            assert reaction["hit"] is (strike != "miss")
            assert state.first_hostility[MOVER] == "ally"
            assert MOVER in state.encounter_facts["attacked"]
            if strike == "miss":
                assert state.encounter_facts["misses"][warrior] == [MOVER]
            assert fight.sd.member_state(warrior).weapon_used
            assert not fight.sd.member_state(target).weapon_used
        if strike == "drop":
            assert participant(state, MOVER).is_fallen
            assert require_spatial(state)["positions"][MOVER] == pos(5)
            assert participant(state, target).hp_current == 100
            assert all(not packet.get("attack_resolved") for packet in result["packets"] if packet["actor_id"] == MOVER)
            rolls.assert_called_once()
            damage.assert_called_once()
            return
        assert result["next"]["waiting_on"]["stage"] == "post_roll"
        assert require_spatial(state)["positions"][MOVER] == pos(20)
        assert state.held_actions[0]["movement_remaining"] == 13
        assert state.held_actions[0]["melee_approach"]["movement_spent_ft"] == 17
        assert rolls.call_count == (1 if strike == "decline" else 2)
        packets = await fight.drain()
        assert any(packet["actor_id"] == MOVER and packet["hit"] for packet in packets)
        assert not any(packet.get("reaction") == STRIKE for packet in packets)
        assert participant(await fight.reload(), target).hp_current == 96


@pytest.mark.parametrize("fight", ["hollow_gnasher"], indirect=True)
async def test_a_fallen_mover_loses_every_composite_swing(fight: GnasherHarness) -> None:
    warrior, target = fight.players
    state = await fight.reload()
    participant(state, MOVER).hp_current = 1
    await fight.persist()
    with (
        patch("check_resolution.dice_roll", return_value=_d20(15)) as rolls,
        patch("check_resolution_attack.dice_roll", return_value=_damage_die(4)),
    ):
        result = await advance_to_departure(fight, composite=True)
        assert result["next"]["waiting_on"]["stage"] == "movement"
        assert len([head for head in (await fight.reload()).held_actions if head["actor_id"] == MOVER]) == 2
        await activate_as(fight, warrior)
        result = await fight.command("resolve_phase", {})
    state = await fight.reload()
    assert participant(state, MOVER).is_fallen and require_spatial(state)["positions"][MOVER] == pos(5)
    assert participant(state, target).hp_current == 100
    attacks = [packet for packet in result["packets"] if packet["actor_id"] == MOVER]
    assert len(attacks) == 2 and all(not attack["resolved"] for attack in attacks)
    rolls.assert_called_once()
