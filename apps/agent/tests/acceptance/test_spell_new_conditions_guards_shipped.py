# proof-family: combat
"""Shipped content coverage for spell new conditions guards."""

import pytest
from _kismet_fate_fixtures import game_tools
from acceptance._capstone_helpers import _enemy
from acceptance._catalog_cutover_helpers import started as started
from acceptance._spell_hostile_condition_helpers import (
    cast_spell,
    expose_choir,
    play,
    receipt,
    reload,
    set_foe,
)
from acceptance._spell_hostile_condition_helpers import dev_db_pool as dev_db_pool
from acceptance.test_architect_fight import isolated_content_cache as isolated_content_cache
from acceptance.test_architect_fight import mock_combat_agent_factory as mock_combat_agent_factory
from acceptance.test_architect_fight import pos
from acceptance.test_architect_reaction import archers as archers
from acceptance.test_architect_reaction import cast, declare, wall_raised
from acceptance.test_spell_new_conditions import FIRE, SLOW, slow
from combat.test_spell_damage_lands import prepare_spell, saved_player
from combat.test_spell_damage_lands import spell_fight as spell_fight
from voice_condition_fixtures import participant, spatial_record

import character_spells
import combat_recharge
import combat_turn
import db
from activate_tools import activate

pytestmark = pytest.mark.pack_acceptance


@pytest.mark.parametrize("spell", [FIRE, SLOW])
async def test_condition_save_resumes_each_recipient_once(spell_fight, spell, rolls):
    ctx = spell_fight
    caster = ctx.userdata.player_id
    await prepare_spell(ctx, spell)
    for foe in ("foe", "second", "third"):
        await set_foe(ctx, foe_id=foe)
    for foe in ("foe", "second", "third"):
        spatial_record(ctx.userdata.combat_state)["positions"][foe]["x"] = 25
    pool = await db.get_pool()
    await pool.execute(
        """UPDATE players SET data=jsonb_set(data,'{divine_favor}','{"patron":"kismet","level":40,"max":100}')
           WHERE player_id=$1""",
        caster,
    )
    before = await saved_player(caster)
    declaration = slow(caster, "foe", "second", "third") if spell == SLOW else cast_spell(caster, FIRE)
    await combat_turn.declare_phase(ctx, [declaration])
    call = game_tools(ctx.userdata, combat_turn.resolve_phase, activate)
    with rolls({20: [1, 20, 1]}):
        result = await call("resolve_phase")
        for target in ("foe", "second", "third"):
            offer = result["fate_offer"]
            assert offer["roller_id"] == target
            state = await reload(ctx)
            if target == "second":
                continuation = state.ally_continuation
                assert continuation is not None
                checkpoint = continuation["steps"]["spell_condition"]["results"]
                assert [(r["target_id"], r["save"]["roll"]) for r in checkpoint] == [("foe", 1)]
                assert participant(state, "foe").conditions
                assert not participant(state, target).conditions
            result = await call("activate", id="kismet_fates_thread", offer_id=offer["offer_id"], keep="original")
    cast = receipt(result["packets"], caster)
    assert [(r["target_id"], r["save"]["roll"]) for r in cast["condition_results"]] == [
        ("foe", 1),
        ("second", 20),
        ("third", 1),
    ]
    assert cast["condition_targets"] == ["foe", "third"]
    state = await reload(ctx)
    assert len(participant(state, "foe").conditions) == len(participant(state, "third").conditions) == 1
    assert not participant(state, "second").conditions
    assert (await saved_player(caster))["focus"]["current"] == before["focus"]["current"] - (5 if spell == SLOW else 2)


async def test_choir_redirects_one_recipient_without_moving_cube(started):
    ctx, _ = await started("hollow_choir", player_class="druid")
    await expose_choir(ctx)
    caster = ctx.userdata.player_id
    await character_spells.record_learned(caster, FIRE, "discovery")
    await set_foe(ctx, foe_id="in_cube")
    await set_foe(ctx, foe_id="near_caster")
    positions = spatial_record(ctx.userdata.combat_state)["positions"]
    positions.update(choir_zone=pos(30), in_cube=pos(32), near_caster=pos(2))
    packets, state = await play(ctx, cast_spell(caster, FIRE, "choir_zone"), face=1)
    results = receipt(packets, caster)["condition_targets"]
    assert results == [caster, "in_cube"]
    assert participant(state, caster).conditions[0]["source"] == FIRE
    for target in ("choir_zone", "near_caster"):
        assert not any(c["type"] == "outlined" for c in participant(state, target).conditions)


async def test_architect_intercepts_only_one_cube_delivery_in_round(archers, rolls):
    first, second, _ = archers.players
    for actor in (first, second):
        await archers.pool.execute(
            "UPDATE players SET data=jsonb_set(data,'{class}','\"druid\"') WHERE player_id=$1", actor
        )
        await character_spells.record_learned(actor, FIRE, "discovery")
    state = await archers.reload()
    owner = state.family_records["architect"]["owner_id"]
    for _ in range(3):
        combat_recharge.spend(participant(state, owner), combat_recharge.LEGENDARY_RESISTANCE, state.round_number)
    state.participants.append(_enemy("in_cube", 100))
    state.initiative_order.append("in_cube")
    spatial_record(state)["positions"].update(in_cube=pos(-20, 25), **{second: pos(-25, 40)})
    spatial_record(state)["speeds"]["in_cube"] = 30
    before = await archers.persist()
    await declare(archers, cast(first, FIRE, owner), cast(second, FIRE, owner))
    with rolls({20: [1, 1]}):
        result = await archers.command("resolve_phase", {})
    first_cast, second_cast = (receipt(result["packets"], actor) for actor in (first, second))
    assert first_cast["condition_targets"] == ["in_cube"]
    assert second_cast["condition_targets"] == [owner]
    assert second_cast["condition_results"][1]["condition_outcome"] == "already_held"
    state = await archers.reload()
    wall = wall_raised(before, state, first)
    assert not wall.conditions
    assert participant(state, owner).conditions[0]["originating_participant_id"] == second
