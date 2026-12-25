# proof-family: combat
"""Shipped content coverage for spell condition caster guard."""

import json

import pytest
from acceptance._capstone_helpers import _resolve_round
from acceptance._spell_hostile_condition_helpers import (
    HOLD,
    STUN,
    cast_spell,
    defend,
    instance,
    receipt,
    reload,
    set_foe,
)
from acceptance._spell_hostile_condition_helpers import dev_db_pool as dev_db_pool
from combat.test_spell_damage_lands import saved_player
from combat.test_spell_damage_lands import spell_fight as spell_fight
from voice_condition_fixtures import participant

import choir_encounter
import combat_turn
import db
from activate_tools import activate

pytestmark = pytest.mark.pack_acceptance


@pytest.mark.parametrize("face", [1, 20])
async def test_held_initial_save_resumes_after_reload_with_one_debit(spell_fight, face, rolls):
    ctx = spell_fight
    session = ctx.userdata
    player = session.player_id
    await set_foe(ctx)
    pool = await db.get_pool()
    await pool.execute(
        "UPDATE players SET data=jsonb_set(data,'{divine_favor}',$2::jsonb) WHERE player_id=$1",
        player,
        '{"patron":"kismet","level":40,"max":100}',
    )
    before = await saved_player(player)
    await combat_turn.declare_phase(ctx, [cast_spell(player, HOLD), defend("foe")])
    with rolls({20: [face]}):
        async with session.fate_lock:
            offered = json.loads(await combat_turn.resolve_phase(ctx))["fate_offer"]
    saved = await reload(ctx)
    assert offered["roller_id"] == "foe" and offered["roll_kind"] == "save"
    assert participant(saved, "foe").conditions == []
    assert (await saved_player(player))["focus"]["current"] == before["focus"]["current"] - 3

    with rolls({20: [1] if face == 1 else []}):
        async with session.fate_lock:
            kept = json.loads(await activate(ctx, "kismet_fates_thread", offer_id=offered["offer_id"], keep="original"))
        await _resolve_round(ctx)
    cast = receipt(kept["packets"], player)
    assert cast["save"]["roll"] == face
    expected = [instance("paralyzed", HOLD, player, "wis")] if face == 1 else []
    assert participant(await reload(ctx), "foe").conditions == expected
    assert (await saved_player(player))["focus"]["current"] == before["focus"]["current"] - 3


async def test_redirected_stun_checks_the_effective_recipient(spell_fight, rolls):
    ctx = spell_fight
    player = ctx.userdata.player_id
    await set_foe(ctx, "hollow_choir", hp=70)
    state = ctx.userdata.combat_state
    participant(state, player).hp_current = 28
    choir_encounter.initialize(state)
    state.family_records["choir"]["phase"] = "exposed"
    await combat_turn.declare_phase(ctx, [cast_spell(player, STUN), defend("foe")])
    with rolls({20: [1, 1]}):
        first = json.loads(await combat_turn.resolve_phase(ctx))
    cast = receipt(first["packets"], player)
    saved = await reload(ctx)
    assert cast["target_id"] == player
    assert cast.get("condition_outcome") == "ineligible_target"
    assert participant(saved, player).conditions == participant(saved, "foe").conditions == []
