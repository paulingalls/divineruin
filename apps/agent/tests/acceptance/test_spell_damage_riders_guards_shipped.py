# proof-family: combat
"""Shipped content coverage for spell damage riders guards."""

import json
from types import SimpleNamespace

import pytest
from acceptance._capstone_helpers import _resolve_round
from acceptance._catalog_cutover_helpers import started as started
from acceptance._enemy_opportunity_helpers import attack as enemy_attack
from acceptance._enemy_opportunity_helpers import fight as fight
from acceptance._spell_hostile_condition_helpers import (
    STUN,
    add_player,
    cast_spell,
    defend,
    expose_choir,
    play,
    receipt,
    reload,
)
from acceptance._spell_hostile_condition_helpers import dev_db_pool as dev_db_pool
from acceptance.defensive_reactions_harness import SHIELD, defense_fight, spend
from acceptance.test_architect_fight import isolated_content_cache as isolated_content_cache
from acceptance.test_architect_fight import mock_combat_agent_factory as mock_combat_agent_factory
from acceptance.test_architect_reaction import archers as archers
from acceptance.test_architect_reaction import assert_cost, bow, cast, caster_pools, set_favor, teach
from acceptance.test_architect_reaction import declare as declare_archers
from acceptance.test_spell_damage_riders import FROST, JUDGMENT, RIDERS, SPARK, resolve_step, rider_foe
from acceptance.test_spell_damage_riders_guards import BOLT, harmonic_available, harmonic_save
from acceptance.test_still_anchors import fresh_session
from combat.test_area_spell_recipients import add_enemies
from combat.test_spell_damage_lands import prepare_spell
from combat.test_spell_damage_lands import spell_fight as spell_fight
from livekit.agents import ToolError
from voice_condition_fixtures import participant

import character_spells
import combat_recharge
import combat_turn
import db
import db_mutations
import spells

pytestmark = pytest.mark.pack_acceptance


async def test_area_rider_keeps_each_recipients_save_health_and_immunity(spell_fight, monkeypatch, rolls):
    ctx = spell_fight
    caster = ctx.userdata.player_id
    spell_id = "divine_flame_strike"
    await prepare_spell(ctx, spell_id)
    ally = await add_player(ctx, "mage")
    choir = await rider_foe(ctx, "hollow_choir", foe_id="choir")
    assert "restrained" in choir.condition_immunities
    pool = await db.get_pool()
    row = json.loads(await pool.fetchval("SELECT data FROM spells WHERE id=$1", spell_id))
    row["combat_damage"]["rider"] = {"condition": "restrained", "expires": "target_turn_end"}
    monkeypatch.setitem(spells._spells, spell_id, spells.parse_spell_row(spell_id, row))
    await add_enemies(
        ctx,
        {
            "foe": (0, 0, 0),
            "saved": (1, 0, 0),
            "lethal": (2, 0, 0),
            "choir": (3, 0, 0),
            ally: (4, 0, 0),
            "outside": (20, 0, 0),
        },
    )
    state = ctx.userdata.combat_state
    participant(state, ally).initiative = 5
    participant(state, "lethal").hp_current = 1
    participant(state, "saved").attributes["dexterity"] = 40
    await db_mutations.save_combat_state(state.combat_id, state.to_dict())
    await combat_turn.declare_phase(ctx, [cast_spell(caster, spell_id)])
    with rolls({20: [2] * 5, 6: [2, 3] * 10}), harmonic_save(20):
        response = await resolve_step(ctx)
    results = {r["target_id"]: r for r in receipt(response["packets"], caster)["damage_results"]}
    saved = await reload(ctx)
    assert set(results) == {"foe", "lethal", "saved", "choir", ally}
    assert results[ally]["condition_inflicted"] == "restrained"
    assert "inflicted_round" not in participant(saved, ally).conditions[0]
    assert results["foe"]["condition_inflicted"] == "restrained"
    assert participant(saved, "foe").conditions[0]["type"] == "restrained"
    assert results["saved"]["save"]["success"] and results["saved"]["damage"] == 4, results["saved"]
    assert results["lethal"]["target_fallen"]
    assert results["choir"]["condition_immune"] == "restrained" and results["choir"]["damage"] > 0
    for excluded in ("saved", "lethal", "choir", "outside"):
        assert "condition_inflicted" not in results.get(excluded, {})
        assert not participant(saved, excluded).conditions
    assert participant(saved, "outside").hp_current == 100


async def test_reactive_wall_takes_spark_damage_but_no_rider(archers, rolls):
    await teach(archers, SPARK)
    caster = archers.players[0]
    state = await archers.reload()
    owner = state.family_records["architect"]["owner_id"]
    await declare_archers(archers, cast(caster, SPARK, owner))
    with rolls({20: [18], 4: [4] * 4}):
        result = await archers.command("resolve_phase", {})
    packet = next(p for p in result["packets"] if p["actor_id"] == caster)
    wall_id = packet["reactive_architecture"]["wall_id"]
    damage = packet["cast"]["damage_result"]
    after = await archers.reload()
    assert damage["target_id"] == wall_id and damage["damage"] > 0
    assert "condition_inflicted" not in damage
    assert not participant(after, wall_id).conditions and not participant(after, owner).conditions


async def test_judgment_rider_triggers_legendary_resistance_below_damage_threshold(archers, rolls):
    await teach(archers, JUDGMENT)
    caster = archers.players[0]
    state = await archers.reload()
    owner = state.family_records["architect"]["owner_id"]
    architect = participant(state, owner)
    key = combat_recharge.action_key(combat_recharge.LEGENDARY_RESISTANCE)
    prior = architect.action_ledger[key]["remaining"]
    state.family_records["architect"]["reaction_round"] = state.round_number
    await archers.persist()
    await declare_archers(archers, cast(caster, JUDGMENT, owner))
    with rolls({20: [1], 8: [1] * 8}):
        result = await archers.command("resolve_phase", {})
    damage = receipt(result["packets"], caster)["damage_result"]
    saved = participant(await archers.reload(), owner)
    assert damage["damage"] == 8 and 8 * damage["damage"] < architect.hp_current
    assert damage["save"]["success_override"] == "Legendary Resistance"
    assert saved.action_ledger[key]["remaining"] == prior - 1 and not saved.conditions


@pytest.mark.parametrize("spell_id,condition,face", [RIDERS[0], RIDERS[1]])
async def test_fate_holds_the_rider_until_damage_is_committed(archers, spell_id, condition, face, rolls):
    spell = await teach(archers, spell_id)
    await set_favor(archers, "kismet", 40)
    caster = archers.players[0]
    state = await archers.reload()
    owner = state.family_records["architect"]["owner_id"]
    state.family_records["architect"]["reaction_round"] = state.round_number
    architect = participant(state, owner)
    key = combat_recharge.action_key(combat_recharge.LEGENDARY_RESISTANCE)
    architect.action_ledger[key]["remaining"] = 0
    await archers.persist()
    before = await caster_pools(caster)
    await declare_archers(archers, cast(caster, spell_id, owner))
    with rolls({20: [face + (4 if spell_id == FROST else 0)]}):
        held = await archers.command("resolve_phase", {})
    assert held["fate_offer"]["die"] == (19 if spell_id == FROST else 1)
    saved = await archers.reload()
    assert participant(saved, owner).hp_current == architect.hp_current
    assert not participant(saved, owner).conditions
    paid = await caster_pools(caster)
    with rolls({}):
        await fresh_session(archers, saved)
    with rolls({6: [2] * 8} if spell_id == FROST else {8: [1] * 8}):
        result = await archers.command("resolve_phase", {})
    damage = receipt(result["packets"], caster)["damage_result"]
    saved = participant(await archers.reload(), owner)
    assert damage["condition_inflicted"] == condition
    assert saved.hp_current == architect.hp_current - damage["damage"] < architect.hp_current
    assert [c["type"] for c in saved.conditions] == [condition]
    assert_cost(before, await caster_pools(caster), spell)
    assert await caster_pools(caster) == paid


async def test_harmonic_shield_availability_and_redirect_follow_spark(started, rolls):
    ctx, _ = await started("hollow_choir", player_class="mage")
    assert harmonic_available(await expose_choir(ctx))
    caster = ctx.userdata.player_id
    ally = await add_player(ctx, "mage", (BOLT,))
    state = ctx.userdata.combat_state
    participant(state, caster).initiative = 20
    participant(state, ally).initiative = 15
    await db_mutations.save_combat_state(state.combat_id, state.to_dict())
    await character_spells.record_learned(caster, SPARK, "discovery")

    bolt = cast_spell(ally, BOLT, "choir_zone")
    with harmonic_save(1):
        before, _ = await play(ctx, defend(caster), bolt, face=18)
    assert receipt(before, ally)["damage_result"]["target_id"] == ally

    await combat_turn.declare_phase(ctx, [cast_spell(caster, SPARK, "choir_zone"), bolt])
    with rolls({20: 18, 4: [4] * 3, 6: [4, 4]}), harmonic_save(1, passing_actor=caster):
        response = await _resolve_round(ctx)
    spark = receipt(response["packets"], caster)["damage_result"]
    assert spark["hit"] and spark["damage"] == 0 and spark["condition_inflicted"] == "reactions_suppressed"
    assert not harmonic_available(response)
    assert participant(await reload(ctx), "choir_zone").conditions[0]["type"] == "reactions_suppressed"
    assert receipt(response["packets"], ally)["damage_result"]["target_id"] == "choir_zone"

    await combat_turn.declare_phase(ctx, [bolt])
    with rolls({20: 18, 6: [4, 4]}), harmonic_save(1):
        after = await _resolve_round(ctx)
    assert harmonic_available(after)
    assert receipt(after["packets"], ally)["damage_result"]["target_id"] == ally


async def test_redirected_judgment_stays_on_the_caster_through_its_next_turn(spell_fight):
    ctx = spell_fight
    await prepare_spell(ctx, JUDGMENT)
    caster = ctx.userdata.player_id
    await rider_foe(ctx, "hollow_choir")
    packets, saved = await play(ctx, cast_spell(caster, JUDGMENT), defend("foe"), script={20: 1, 8: 1})
    damage = receipt(packets, caster)["damage_result"]
    assert damage["target_id"] == caster and damage["condition_inflicted"] == "stunned"
    assert not participant(saved, "foe").conditions
    assert participant(saved, caster).conditions[0]["type"] == "stunned"
    with pytest.raises(ToolError, match="stunned"):
        await combat_turn.declare_phase(ctx, [defend(caster), defend("foe")])
    _, saved = await play(ctx, defend("foe"))
    assert not participant(saved, caster).conditions
    await play(ctx, defend(caster), defend("foe"))


async def test_stunned_architect_cannot_raise_a_wall(archers, rolls):
    caster, archer, _ = archers.players
    await teach(archers, STUN)
    state = await archers.reload()
    owner = state.family_records["architect"]["owner_id"]
    participant(state, owner).hp_current = 75
    state.family_records["architect"]["reaction_round"] = state.round_number
    await archers.persist()
    await declare_archers(archers, cast(caster, STUN, owner))
    with rolls({20: [1]}):
        packets = await archers.drain()
    assert receipt(packets, caster)["condition_inflicted"] == "stunned"
    before = await archers.reload()
    await archers.command("declare_phase", {"declarations": [bow(archer, owner)]})
    with rolls({20: [20], 6: [4, 4]}):
        result = await archers.command("resolve_phase", {})
    strike = next(p for p in result["packets"] if p["actor_id"] == archer)
    assert strike["target"] == participant(before, owner).name and strike["damage"] > 0
    assert "reactive_architecture" not in strike
    assert (await archers.reload()).family_records["architect"]["structure_ids"] == before.family_records["architect"][
        "structure_ids"
    ]


async def test_redirected_spark_suppresses_the_mages_reaction_until_next_turn(reset_db_pool, rolls):
    async with defense_fight("mage", ally_archetype="mage") as harness:
        mage = harness.players[0]
        enemy = harness.enemies[0]
        await character_spells.record_learned(mage, SPARK, "discovery")
        await rider_foe(SimpleNamespace(userdata=harness.sd), "hollow_choir", foe_id="choir")
        state = await harness.reload()
        assert SHIELD in participant(state, mage).reaction_ids
        await harness.command(
            "declare_phase",
            {
                "declarations": [
                    {
                        "kind": "interact",
                        "actor_id": mage,
                        "action": "choir_search_arcana",
                        "target_id": "choir_sound",
                        "reshape": [],
                    }
                ]
            },
        )
        with rolls({20: 20}):
            await harness.drain()
        choir = (await harness.reload()).family_records["choir"]
        assert choir is not None and choir["phase"] == "exposed"
        blade = enemy_attack(enemy, mage, "Short Sword")
        await harness.command("declare_phase", {"declarations": [blade]})
        with rolls({20: 18}):
            await spend(harness, SHIELD, stage="pre_roll")
        with rolls({20: [18], 6: [4]}):
            await harness.drain()

        await harness.command("declare_phase", {"declarations": [cast(mage, SPARK, "choir"), blade]})
        with rolls({20: 18, 4: [4] * 4}), harmonic_save(1):
            result = await harness.command("resolve_phase", {})
        spark = receipt(result["packets"], mage)["damage_result"]
        assert spark["target_id"] == mage and spark["condition_inflicted"] == "reactions_suppressed"
        saved = await harness.reload()
        assert participant(saved, mage).conditions[0]["originating_participant_id"] == mage
        with rolls({}):
            refusal = await harness.command("activate", {"id": SHIELD}, error=True)
        assert "cannot take reactions" in refusal
        with rolls({20: 18, 6: [4]}):
            result = await harness.command("resolve_phase", {})
        assert result["next"]["waiting_on"] is None
        assert any(p["actor_id"] == enemy and p.get("damage", 0) > 0 for p in result["packets"])
        if (await harness.reload()).round_number == saved.round_number:
            with rolls({}):
                await harness.drain()

        await harness.command("declare_phase", {"declarations": [blade]})
        with rolls({20: 18}):
            await spend(harness, SHIELD, stage="pre_roll")
        assert not participant(await harness.reload(), mage).conditions
