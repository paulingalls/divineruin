# proof-family: combat
"""Shipped content coverage for spell lasting buffs guards."""

import json

import pytest
from acceptance._spell_hostile_condition_helpers import add_player, attack, cast_spell, set_foe
from acceptance._spell_hostile_condition_helpers import dev_db_pool as dev_db_pool
from acceptance.test_spell_bless_lifecycle import context, swing
from acceptance.test_spell_lasting_buffs import PROTECTION, WARD
from acceptance.test_still_absorption import clock as clock
from acceptance.test_still_paradise_trap import paradise as paradise
from combat.test_spell_damage_lands import saved_player
from combat.test_spell_damage_lands import spell_fight as spell_fight
from voice_condition_fixtures import participant

import combat_turn
import db
import db_mutations
from activate_tools import activate

pytestmark = pytest.mark.pack_acceptance


async def test_protection_covers_still_arrival_and_dwell(paradise, clock, rolls):
    from acceptance.seeds import seed_known_spells
    from acceptance.test_still_absorption import HOUR, advance, background, charm
    from acceptance.test_still_paradise_trap import command, exploration

    walk, _, zone = paradise
    caster, guest = walk.players
    await seed_known_spells(walk.pool, caster, (PROTECTION,))
    await activate(context(caster), PROTECTION)
    with rolls({20: [5, 19, 5]}):
        arrival = await command(walk, "move_player", zone)
    assert not await charm(caster, zone)
    assert await charm(guest, zone)
    assert "Iona does not want to leave" in json.dumps(arrival["still"])

    await exploration(walk)
    with rolls({20: [5, 5, 19]}):
        async with background(walk) as tick:
            await advance(clock, tick, HOUR)
            assert await charm(guest, zone)

            cast_ctx = context(caster)
            cast_ctx.userdata = walk.sd
            await activate(cast_ctx, PROTECTION, target_id=guest)
            await advance(clock, tick, HOUR)
            assert not await charm(guest, zone)


@pytest.mark.parametrize("spell", [WARD, PROTECTION])
async def test_held_hollow_attack_keeps_original_mode_and_damage(spell_fight, spell, rolls):
    from acceptance._spell_hostile_condition_helpers import reload

    ctx = spell_fight
    caster = ctx.userdata.player_id
    ally = await add_player(ctx, "warrior")
    foe = await set_foe(ctx, "hollow_gnasher")
    state = ctx.userdata.combat_state
    target = participant(state, ally)
    target.hp_current = target.hp_max = 28
    target.ac = 18
    action = next(action for action in foe.action_pool if action["name"] == "Claw")
    action.update(damage="12d1", damage_type="fire")
    await db_mutations.save_combat_state(state.combat_id, state.to_dict())
    await (await db.get_pool()).execute(
        "UPDATE players SET data=jsonb_set(data,'{divine_favor}',$2::jsonb) WHERE player_id=$1",
        caster,
        '{"patron":"kismet","level":40,"max":100}',
    )
    await combat_turn.declare_phase(ctx, [cast_spell(caster, spell, ally), attack(foe.id, "Claw", ally)])
    with rolls({20: [19] if spell == WARD else [19, 5]}):
        offer = None
        for _ in range(4):
            async with ctx.userdata.fate_lock:
                packet = json.loads(await combat_turn.resolve_phase(ctx))
            if offer := packet.get("fate_offer"):
                break
    assert offer is not None
    state = await reload(ctx)
    assert participant(state, ally).hp_current == (await saved_player(ally))["hp"]["current"] == 28
    with rolls({1: [1] * 12} if spell == WARD else {}):
        async with ctx.userdata.fate_lock:
            resumed = json.loads(
                await activate(ctx, "kismet_fates_thread", offer_id=offer["offer_id"], keep="original")
            )
    result = swing(resumed["packets"], foe.id)
    expected = (19, True, 6) if spell == WARD else (5, False, 0)
    assert (result["roll"], result["hit"], result.get("damage", 0)) == expected
    assert (await saved_player(ally))["hp"]["current"] == 28 - expected[2]
