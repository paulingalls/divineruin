# proof-family: combat
"""Shipped content coverage for spell bless lifecycle."""

import json

import pytest
from _kismet_fate_fixtures import game_tools
from _kismet_unravel_fixtures import GIFT
from _kismet_unravel_fixtures import unravel as unravel
from acceptance._capstone_helpers import _resolve_round
from acceptance._spell_hostile_condition_helpers import attack, cast_spell, defend, play, reload, set_foe
from acceptance._spell_hostile_condition_helpers import dev_db_pool as dev_db_pool
from acceptance.test_spell_bless_lifecycle import (
    BLESS,
    DETECT,
    blessed_fight_without_caster,
    ooc_player,
    save_total,
    swing,
)
from combat._round_checkpoint_helpers import Fight
from combat.test_spell_damage_lands import saved_player
from combat.test_spell_damage_lands import spell_fight as spell_fight
from voice_condition_fixtures import participant

import combat_turn
import db
from activate_tools import activate

pytestmark = pytest.mark.pack_acceptance


async def test_combat_departure_releases_carried_bless_and_keeps_checkpoints(unravel):
    fight = unravel
    ally, caster = fight.ids
    sd = fight.session
    baseline = await blessed_fight_without_caster(fight)
    await fight.reload()
    assert all(c["type"] != "blessed" for c in participant(sd.combat_state, ally).conditions)
    assert (await saved_player(caster))["concentration"]["spell_id"] is None
    assert await save_total(ally) == baseline
    # Enemy pockets, timed oaths and Unravel Fate still read the round history.
    assert [c["round_number"] for c in sd.combat_state.round_checkpoints] == [1, 2]


@pytest.mark.parametrize("legacy", [False, True], ids=["current", "legacy"])
async def test_unravel_after_departure_does_not_restore_the_departed_bless(unravel: Fight, legacy: bool) -> None:
    fight = unravel
    ally, caster = fight.ids
    sd = fight.session
    baseline = await blessed_fight_without_caster(fight, legacy=legacy)
    if legacy:
        checkpoints = (await fight.row())["round_checkpoints"]
        assert [c["combat"]["encounter_facts"]["party_aggressors"] for c in checkpoints] == [None, None]
    await fight.call("activate", id=GIFT)
    assert sd.combat_state.round_number == 1
    if legacy:
        assert (await fight.row())["encounter_facts"]["party_aggressors"] is None
    assert all(c["type"] != "blessed" for c in participant(sd.combat_state, ally).conditions)
    assert (await saved_player(caster))["concentration"]["spell_id"] is None
    await fight.reload()
    assert all(c["type"] != "blessed" for c in participant(sd.combat_state, ally).conditions)
    assert await save_total(ally) == baseline


async def test_held_bless_attack_keeps_the_original_die(spell_fight, rolls):
    ctx = spell_fight
    caster = ctx.userdata.player_id
    await set_foe(ctx)
    opening, _ = await play(ctx, attack(caster, "Training Blade", "foe"), defend("foe"), face=17)
    baseline = swing(opening, caster)["attack_total"] - 17
    await play(ctx, cast_spell(caster, BLESS, caster), defend("foe"))
    player = await saved_player(caster)
    await (await db.get_pool()).execute(
        "UPDATE players SET data=jsonb_set(data,'{divine_favor}',$2::jsonb) WHERE player_id=$1",
        caster,
        '{"patron":"kismet","level":40,"max":100}',
    )
    await combat_turn.declare_phase(ctx, [attack(caster, "Training Blade", "foe"), defend("foe")])
    with rolls({20: [20], 4: [3]}):
        async with ctx.userdata.fate_lock:
            offered = json.loads(await combat_turn.resolve_phase(ctx))["fate_offer"]
    await reload(ctx)
    with rolls({8: [1, 1]}):
        async with ctx.userdata.fate_lock:
            kept = json.loads(await activate(ctx, "kismet_fates_thread", offer_id=offered["offer_id"], keep="original"))
        await _resolve_round(ctx)
    assert swing(kept["packets"], caster)["attack_total"] == 20 + baseline + 3
    state = await reload(ctx)
    assert participant(state, caster).conditions[0]["sustaining_caster_ids"] == [caster]
    assert (await saved_player(caster))["concentration"] == player["concentration"]
    ordinary, _ = await play(
        ctx, attack(caster, "Training Blade", "foe"), defend("foe"), script={20: [17], 4: [3], 8: [1]}
    )
    assert swing(ordinary, caster)["attack_total"] == 17 + baseline + 3


async def test_bless_replacement_leaves_one_caster_until_combat_ends(unravel):
    from _kismet_fate_fixtures import defend as defend_packet
    from _kismet_unravel_fixtures import patch_player

    import character_spells
    from combat_end import end_combat

    fight = unravel
    second, first = fight.ids
    await patch_player(fight, second, focus={"current": 10, "max": 10})
    for pid, spells in ((first, (BLESS, DETECT)), (second, (BLESS,))):
        for spell in spells:
            await character_spells.record_learned(pid, spell, "discovery", conn=fight.pool)
    await fight.invoke(game_tools(fight.session, activate), "activate", actor=first, id=BLESS, target_id=first)
    await fight.start()
    for caster, spell, targets in ((second, BLESS, [first]), (first, DETECT, [])):
        state = fight.session.combat_state
        await fight.declare(
            {"kind": "ability", "actor_id": caster, "action": spell, "targets": targets, "argument_type": ""},
            *(defend_packet(p.id) for p in state.participants if p.id != caster),
        )
        await fight.finish_round(state.round_number + 1)
        live = fight.session.combat_state.get_participant(first)
        expected = sorted([first, second]) if spell == BLESS else [second]
        assert [c["sustaining_caster_ids"] for c in live.conditions if c["type"] == "blessed"] == [expected]
    assert (await saved_player(first))["conditions"][0]["sustaining_caster_ids"] == [first]
    await fight.invoke(game_tools(fight.session, end_combat), "end_combat", outcome="fled")
    assert (await saved_player(first))["conditions"] == []
    assert (await saved_player(second))["concentration"]["spell_id"] is None

    control = await ooc_player()
    assert await save_total(first) == await save_total(control)
