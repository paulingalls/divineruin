"""Zhael's held d20 composes with the sprint's melee approach, Sneak Attack and attack spells."""

from unittest.mock import patch

import pytest
from _unbound_path_fixtures import world as world
from _zhael_fate_fixtures import attack, defend, fate_combat_tools, keep_original, seat_follower
from acceptance._capstone_helpers import _build_state, _d20, _damage_die, _enemy, _player
from acceptance.test_kaelen_iron_resolve_capstone import required_player

import db_mutations
from combat_attack_roll import roll_attack


async def test_held_spell_attack_outside_the_choir_waits_for_the_choice(world):
    await seat_follower(world)
    pid = world.ids[0]
    state = _build_state(pid, pid, [_enemy("foe", 30)])
    session = world.ctx.userdata
    call = fate_combat_tools(session, state)
    try:
        await call(
            "declare_phase",
            declarations=[
                {**defend(pid), "kind": "ability", "action": "arcane_bolt", "targets": ["foe"]},
                defend("foe"),
            ],
        )
        with (
            patch("check_resolution.dice_roll", side_effect=[_d20(1), _d20(20)]),
            patch("check_resolution_attack.dice_roll", return_value=_damage_die(4)) as damage,
        ):
            offer = (await call("resolve_phase"))["fate_offer"]
            assert offer["roll_kind"] == "attack" and offer["die"] == 1
            assert required_player(session.combat_state, "foe").hp_current == 30 and not damage.called
            await call("activate", id="zhael_fates_thread", offer_id=offer["offer_id"])
            settled = await call("activate", id="zhael_fates_thread", offer_id=offer["offer_id"], keep="reroll")
        landed = settled["packets"][0]["cast"]["damage_result"]
        assert landed["hit"] and landed["critical"] and landed["roll"] == 20
        saved = await db_mutations.load_combat_state(state.combat_id)
        assert required_player(saved, "foe").hp_current == 30 - landed["damage"] < 30
    finally:
        await db_mutations.delete_combat_state(state.combat_id)


async def test_held_extra_attack_swings_land_sneak_attack_once(world):
    await seat_follower(world, archetype="rogue")
    pid = world.ids[0]
    state = _build_state(pid, pid, [_enemy("foe", 60)])
    rogue = required_player(state, pid)
    rogue.archetype_id, rogue.level, rogue.attack_mod, rogue.enhancers = "rogue", 5, 25, ["extra_attack"]
    ally = _player("ally")
    state.participants.append(ally)
    state.initiative_order.append(ally.id)
    assert state.spatial is not None
    state.spatial["positions"].update(foe={"x": 5, "y": 0, "z": 0}, ally={"x": 10, "y": 0, "z": 0})
    state.spatial["speeds"]["ally"] = 30
    session = world.ctx.userdata
    call = fate_combat_tools(session, state)
    try:
        await call("declare_phase", declarations=[attack(pid, "foe"), defend("foe"), defend("ally")])
        with (
            patch("check_resolution.dice_roll", side_effect=[_d20(20), _d20(14)]),
            patch("check_resolution_attack.dice_roll", return_value=_damage_die(3)),
        ):
            first = (await call("resolve_phase"))["fate_offer"]
            held = await db_mutations.load_combat_state(state.combat_id)
            assert required_player(held, pid).sneak_attack_round != state.round_number
            second = (await keep_original(call, first))["fate_offer"]
            assert second["roller_id"] == pid and second["roll_kind"] == "attack"
            held = await db_mutations.load_combat_state(state.combat_id)
            assert required_player(held, pid).sneak_attack_round == state.round_number
            first, second = (await keep_original(call, second))["packets"][0]["attacks"]
        assert first["critical"] and (first["sneak_attack_dice"], first["damage"]) == ("4d6", 9)
        assert (second["sneak_attack_dice"], second["damage"]) == (None, 3)
    finally:
        await db_mutations.delete_combat_state(state.combat_id)


@pytest.mark.parametrize("first_face", [2, 15], ids=["miss", "hit_without_advantage"])
def test_sneak_attack_is_spent_only_when_its_dice_land(first_face):
    """F5: a swing that adds no Sneak dice (a miss, or a hit with no advantage or adjacent ally)
    leaves the round's allowance for a later swing that earns it."""
    state = _build_state("rogue", "rogue", [_enemy("foe", 50)])
    rogue, foe = required_player(state, "rogue"), required_player(state, "foe")
    rogue.archetype_id, rogue.level = "rogue", 1
    plain = rogue.action_pool[0]
    with (
        patch("check_resolution.dice_roll", side_effect=[_d20(first_face), _d20(15), _d20(15)]),
        patch("check_resolution_attack.dice_roll", return_value=_damage_die(3)),
    ):
        first, _ = roll_attack(
            rogue, plain, foe, valdris_ac_bonus=0, combat_state=state, weapon_profile=plain, player={"class": "rogue"}
        )
        assert first.sneak_attack_dice is None and rogue.sneak_attack_round != state.round_number
        earned, _ = roll_attack(
            rogue,
            {**plain, "advantage": True},
            foe,
            valdris_ac_bonus=0,
            combat_state=state,
            weapon_profile=plain,
            player={"class": "rogue"},
        )
    assert earned.hit and earned.sneak_attack_dice == "1d6"
    assert rogue.sneak_attack_round == state.round_number


async def _held_bolt(world, setup, during_hold=lambda state: None):
    """A Zhael mage's Arcane Bolt is held, ``during_hold`` runs on the live state, then the original is kept."""
    await seat_follower(world)
    pid = world.ids[0]
    state = _build_state(pid, pid, [_enemy("foe", 30)])
    setup(state, pid)
    session = world.ctx.userdata
    call = fate_combat_tools(session, state)
    bolt = {**defend(pid), "kind": "ability", "action": "arcane_bolt", "targets": ["foe"]}
    try:
        await call("declare_phase", declarations=[bolt, *(defend(p.id) for p in state.participants[1:])])
        with (
            patch("check_resolution.dice_roll", side_effect=[_d20(15)]),
            patch("check_resolution_attack.dice_roll", return_value=_damage_die(4)),
        ):
            offer = (await call("resolve_phase"))["fate_offer"]
            during_hold(session.combat_state)
            settled = await keep_original(call, offer)
        return settled["packets"][0]["cast"]["damage_result"]
    finally:
        await db_mutations.delete_combat_state(state.combat_id)


async def test_held_spell_attack_never_earns_sneak_attack(world):
    """M17: spell attacks pass weapon_attack=False on the held path too, so a rogue caster beside an
    ally gets no Sneak Attack."""

    def rogue_beside_ally(state, pid):
        required_player(state, pid).archetype_id = "rogue"
        ally = _player("ally")
        state.participants.append(ally)
        state.initiative_order.append(ally.id)
        state.spatial["positions"]["ally"] = dict(state.spatial["positions"]["foe"])
        state.spatial["speeds"]["ally"] = 30

    landed = await _held_bolt(world, rogue_beside_ally)
    assert landed["hit"] and landed["sneak_attack_dice"] is None


async def test_held_spell_attack_finishes_against_a_target_downed_mid_hold(world):
    """M16: a held bolt resumes against its recipient even if something dropped it during the pause."""

    def down(state):
        foe = required_player(state, "foe")
        foe.hp_current, foe.is_fallen = 0, True

    landed = await _held_bolt(world, lambda state, pid: None, down)
    assert landed["hit"] and landed["damage"] > 0 and "resolved" not in landed
