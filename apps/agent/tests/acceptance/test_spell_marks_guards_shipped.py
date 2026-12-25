# proof-family: combat
"""Shipped content coverage for spell marks guards."""

import pytest
from _kismet_fate_fixtures import game_tools
from acceptance._capstone_helpers import _resolve_round
from acceptance._spell_hostile_condition_helpers import add_player, attack, cast_spell, play, reload
from acceptance.test_martial_core_kit import warriors as warriors
from acceptance.test_opportunity_strike import fight as fight
from acceptance.test_spell_marks import (
    BOLT,
    GUIDING,
    INVISIBILITY,
    INVISIBLE,
    MARK,
    has,
    mark_fight,
    swing,
)
from acceptance.test_spell_marks import dev_db_pool as dev_db_pool
from acceptance.test_spell_marks import spell_fight as spell_fight
from acceptance.test_still_anchors import mock_combat_agent_factory as mock_combat_agent_factory
from acceptance.test_vanish import walk as walk
from combat.test_spell_damage_lands import saved_player
from voice_condition_fixtures import participant
from weapon_fixtures import DAGGER

import combat_turn
import db
from activate_tools import activate
from session_data import SessionData

pytestmark = pytest.mark.pack_acceptance


@pytest.mark.parametrize("spell", [False, True])
async def test_marked_attack_resumes_once_after_fate(spell_fight, spell, rolls):
    ctx = spell_fight
    caster, ally = await mark_fight(ctx)
    mage = await add_player(ctx, "mage", (INVISIBILITY,))
    await play(ctx, cast_spell(mage, INVISIBILITY, ally), cast_spell(caster, GUIDING))
    pool = await db.get_pool()
    await pool.execute(
        "UPDATE players SET data=jsonb_set(data,'{divine_favor}',$2::jsonb) WHERE player_id=$1",
        ally,
        '{"patron":"kismet","level":40,"max":100}',
    )
    before = await saved_player(ally)
    declaration = cast_spell(ally, BOLT) if spell else attack(ally, DAGGER["name"], "foe")
    await combat_turn.declare_phase(ctx, [declaration])
    call = game_tools(ctx.userdata, combat_turn.resolve_phase, activate)
    with rolls({20: [3, 17]}):
        first = await call("resolve_phase")
    offer = first["fate_offer"]
    assert (offer["roll_kind"], offer["roller_id"]) == ("attack", ally)
    state = await reload(ctx)
    assert not has(state, "foe", MARK) and has(state, ally, INVISIBLE)
    assert participant(state, "foe").hp_current == 100
    party = ctx.userdata.party
    ctx.userdata = SessionData(
        player_id=ally, room=ctx.userdata.room, combat_state=state, location_id=ctx.userdata.location_id
    )
    ctx.userdata.party = party
    call = game_tools(ctx.userdata, combat_turn.resolve_phase, activate)
    with rolls({6: [1, 1]} if spell else {8: [2]}):
        resolved = await call("resolve_phase")
    if spell:
        cast = next(p["cast"] for p in resolved["packets"] if p["actor_id"] == ally)
        assert cast["condition_removed"] == INVISIBLE
        result = cast["damage_result"]
        assert result["attack_total"] == 23
    else:
        result = swing(resolved["packets"], ally)
        assert result["roll"] == 17 and result["condition_removed"] == INVISIBLE
    assert result["hit"]
    state = await reload(ctx)
    assert participant(state, "foe").hp_current == 100 - result["damage"]
    assert not has(state, ally, INVISIBLE)
    assert (await saved_player(ally))["focus"] == before["focus"]
    await _resolve_round(ctx)
    packets, _ = await play(ctx, attack(ally, DAGGER["name"], "foe"), faces=[3])
    assert swing(packets, ally)["roll"] == 3
