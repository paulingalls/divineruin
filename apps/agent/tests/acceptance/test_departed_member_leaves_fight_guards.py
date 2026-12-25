# proof-family: combat
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from functools import partial
from types import SimpleNamespace
from typing import cast
from unittest.mock import patch

import pytest
from _kismet_unravel_fixtures import unravel as unravel
from acceptance import test_departed_member_leaves_fight as departure
from acceptance._capstone_helpers import _d20
from acceptance._enemy_opportunity_helpers import move
from acceptance._spell_hostile_condition_helpers import dev_db_pool as dev_db_pool
from acceptance.combat_harness_helpers import pos
from acceptance.counter_reactions_harness import RIPOSTE, WEAPON, counter_fight
from acceptance.defensive_reactions_harness import (
    action_packet,
    declare_attacks,
    defense_fight,
    player_row,
)
from acceptance.disruption_reactions_harness import DOUBT, ambush, attack_damage
from acceptance.gnasher_harness import GnasherHarness
from acceptance.test_architect_fight import WORKS, enter
from acceptance.test_departed_member_leaves_fight import GUEST, PRIMARY, Row, Run, depart_guest, run_row, team
from acceptance.test_guardian_intercept import SWORD
from acceptance.test_martial_core_kit import weapon_attack
from acceptance.test_paladin_oath_swear import patch_player as patch_player_record
from acceptance.test_slippery_restrain import advance
from acceptance.test_slippery_restrain import declare as declare_entomb
from acceptance.test_slippery_restrain import mock_combat_agent_factory as mock_combat_agent_factory
from acceptance.test_spell_bless_lifecycle import leave
from acceptance.test_taunt import TAUNT
from acceptance.test_valdris_party_yield import ability_action
from acceptance.turn_undead_harness import TurnFight
from combat._round_checkpoint_helpers import Fight

import ability_persistence
from combat_spatial import require_spatial
from combat_state import CombatState
from conditions import apply_condition
from db_mutations_concentration import update_player_concentration
from db_mutations_conditions import save_player_conditions


async def riposte(run: Run) -> None:
    await declare_attacks(run.fight, run.guest, run.enemies[0])
    run.faces(1, 18)
    await run.pause(RIPOSTE)
    await run.react(run.guest, RIPOSTE)
    await run.pause()


def original_attack(run: Run, state: CombatState) -> None:
    (attack,) = [p for p in run.hits(run.enemies[0]) if p.get("action") == SWORD]
    assert (attack["hit"], attack["roll"]) == (False, 1)
    assert not any(p.get("counter_attack") for p in run.packets)


@asynccontextmanager
async def disruption() -> AsyncIterator[GnasherHarness]:
    async with ambush(DOUBT, fate=True, extra_archetypes=("whisper",)) as fight:
        with attack_damage(12, 7, 6):
            yield fight


async def settled_doubt(run: Run) -> None:
    state = await run.fight.reload()
    caster = state.get_participant(run.guest)
    assert caster is not None
    caster.attributes.update(charisma=24, intelligence=18)
    await run.fight.persist()
    ally = run.players[GUEST]
    await update_player_concentration(ally, "divine_bless", conn=run.fight.pool)
    run.fight.sd.member_state(ally).concentration.spell_id = "divine_bless"
    run.faces(20, 5, 19, 16, 20, 1)
    await run.pause("post_roll")
    await run.react(run.guest, DOUBT)
    await run.react(run.host, DOUBT)
    for _ in range(4):
        await run.resolve()


def no_departed_disruption(run: Run, state: CombatState) -> None:
    (hit,) = run.hits(run.enemies[0])
    ally = run.players[GUEST]
    assert [p["actor_id"] for p in run.packets if p.get("ability_id") == DOUBT] == [run.host]
    assert hit["damage"] == 6 and run.before[ally]["hp"] == run.after[ally]["hp"]


async def wrap_save(run: Run) -> None:
    state = await run.fight.reload()
    for pid in (run.guest, run.host):
        actor = state.get_participant(pid)
        assert actor is not None
        actor.conditions = [{"type": "frightened", "source": run.enemies[0], "duration": None}]
    state.participants.sort(key=lambda p: p.id != run.guest)
    await run.fight.persist()
    await run.defend()
    run.faces(5, 19)
    await run.pause()


def survivor_saved(run: Run, state: CombatState) -> None:
    assert [o["roller_id"] for result in run.results if (o := result.get("fate_offer"))] == [run.host]
    host = state.get_participant(run.host)
    assert host is not None and "frightened" not in {c["type"] for c in host.conditions}


async def echo_strike(run: Run) -> None:
    state = await run.fight.reload()
    echo = state.get_participant(run.guest)
    assert echo is not None
    echo.type = "temporary_hollowed"
    await run.fight.persist()
    await run.declare(weapon_attack(run.guest, run.host, ""))
    await run.pause("pre_roll")


@asynccontextmanager
async def architect_with_rogue() -> AsyncIterator[GnasherHarness]:
    fight = GnasherHarness()
    try:
        await fight.prepare((5, 5), companion=None, location=WORKS)
        await patch_player_record(fight.players[GUEST], **{"class": "rogue"})
        fight.enemies = [cast(dict, (await enter(fight)).family_records["architect"])["owner_id"]]
        with patch("combat_recharge.roll", return_value=SimpleNamespace(total=5)):
            yield fight
    finally:
        await fight.close()


async def entomb(run: Run) -> None:
    state = await run.fight.reload()
    require_spatial(state)["positions"].update({run.guest: pos(5), run.host: pos(40), run.enemies[0]: pos(0)})
    await run.fight.persist()
    await declare_entomb(run.fight, run.enemies[0], run.guest, "Entomb")
    await advance(run.fight, expect_condition_window=True)


def entomb_landed(run: Run, state: CombatState) -> None:
    (receipt,) = [p for p in run.packets if p["actor_id"] == run.enemies[0] and p.get("target_id") == run.guest]
    assert receipt.get("outcome") is None
    assert receipt["condition_inflicted"] == "restrained" and receipt["save_success"] is False


counterattack = partial(counter_fight, RIPOSTE, gear=WEAPON, fate=True)
echo_fight = team(("artificer", "guardian"), library=((PRIMARY, "arcane_shield_spell"),))
ROWS = [
    Row(id="echo-hold", fight=echo_fight, prepare=echo_strike),
]


@pytest.mark.parametrize("row", ROWS, ids=lambda row: row.id)
async def test_departure(reset_db_pool, row: Row) -> None:
    await run_row(row)


async def test_departure_saves_consumption_of_inspiration(reset_db_pool) -> None:
    async with defense_fight("warrior") as fight:
        _, guest = fight.players
        enemy = fight.enemies[0]
        inspired = apply_condition([], "inspired", source="bard")
        await save_player_conditions(guest, inspired, conn=fight.pool)
        state = await fight.reload()
        fighter = state.get_participant(guest)
        assert fighter is not None
        fighter.conditions = inspired
        await fight.persist()
        await fight.command("declare_phase", {"declarations": [weapon_attack(guest, enemy, "")]})
        with patch("check_resolution.dice_roll", return_value=_d20(16)):
            attack = action_packet(await fight.drain(), guest, "Longsword")
        assert attack["consumed_conditions"] == ["inspired"]
        await depart_guest(fight, guest)
        assert (await player_row(guest))["conditions"] == []


async def leave_unravel_guest(fight: Fight, guest: str) -> None:
    assert fight.lifecycle is not None and await fight.lifecycle.authorize(guest)
    await leave(fight.session, guest)


async def test_departure_preserves_the_surviving_warriors_taunt(reset_db_pool) -> None:
    async with defense_fight("warrior") as fight:
        warrior, guest = fight.players
        enemy = fight.enemies[0]
        await ability_persistence.set_elective_equipped(warrior, TAUNT, equipped=True, conn=fight.pool)
        run = Run(fight, GUEST)
        await run.declare(ability_action(warrior, TAUNT, enemy))
        with patch("check_resolution.dice_roll", return_value=_d20(1)):
            await run.resolve()
        await depart_guest(fight, guest)
        target = (await fight.reload()).get_participant(enemy)
        assert target is not None
        (taunt,) = [c for c in target.conditions if c["type"] == "taunted"]
        assert taunt["source"] == warrior


async def test_skeleton_still_fears_its_living_cleric(reset_db_pool) -> None:
    fight = TurnFight()
    try:
        await fight.enter({"skeleton": ("undead", 4)}, ally=True)
        with patch("check_resolution.dice_roll", return_value=_d20(2)):
            effects = fight.cast(await fight.phase(cast=True))["turn_undead"]
        (effect,) = [p for p in effects if p["target_id"] == "skeleton"]
        assert effect["outcome"] == "frightened"
        await depart_guest(fight, fight.players[GUEST])
        skeleton = (await fight.reload()).get_participant("skeleton")
        assert skeleton is not None
        (fear,) = [c for c in skeleton.conditions if c["type"] == "frightened"]
        assert fear["source"] == fight.caster and "turn_undead" in fear
    finally:
        await fight.close()
        await fight.pool.execute("DELETE FROM creatures WHERE id=$1", fight.undead_id)


@pytest.mark.parametrize("mover_seat", [PRIMARY, GUEST], ids=["survivor", "leaver"])
async def test_departure_at_an_ally_movement_window(reset_db_pool, mover_seat: int) -> None:
    async with defense_fight(
        "artificer",
        ally_archetype="artificer",
        library=((PRIMARY, "arcane_shield_spell"), (GUEST, "arcane_shield_spell")),
    ) as fight:
        run = Run(fight, GUEST)
        mover = run.players[mover_seat]
        first, second = fight.enemies
        state = await fight.reload()
        require_spatial(state)["positions"].update({mover: pos(0), first: pos(-5), second: pos(-60)})
        await fight.persist()
        await run.declare(move(mover, 25))
        window = await run.pause("pre_roll")
        assert window["target_id"] == mover
        await depart_guest(fight, run.guest)
        saved = await fight.reload()
        if mover == run.guest:
            assert saved.open_window is None
        else:
            assert saved.open_window is not None and saved.open_window["id"] == window["window_id"]
            await departure.finish(run)
            assert require_spatial(await fight.reload())["positions"][mover] == pos(25)


async def pause_second_doubt(run: Run, first: str, second: str) -> dict:
    with patch("check_resolution.dice_roll", run.roll):
        run.faces(20, 19, 5, 16)
        await run.pause("post_roll")
        await run.react(first, DOUBT)
        await run.react(second, DOUBT)
        await run.pause()
        offer = await run.pause()
    entries = (await run.fight.reload()).held_actions[0]["disruptions"]
    assert [(e["packet"]["actor_id"], bool(e.get("complete"))) for e in entries] == [(first, True), (second, False)]
    assert offer["roll_kind"] == "save"
    return offer
