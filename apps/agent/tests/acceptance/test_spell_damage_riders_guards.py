# proof-family: combat
"""Exclusions and reaction producers exercised through real spell settlement."""

from unittest.mock import patch

import pytest
from acceptance._capstone_helpers import _resolve_round
from acceptance._catalog_cutover_helpers import started as started
from acceptance._enemy_opportunity_helpers import fight as fight
from acceptance._spell_hostile_condition_helpers import (
    STUN,
    add_player,
    cast_spell,
    defend,
    play,
    receipt,
    reload,
)
from acceptance._spell_hostile_condition_helpers import dev_db_pool as dev_db_pool
from acceptance.combat_harness_helpers import isolated_content_cache as isolated_content_cache
from acceptance.combat_harness_helpers import mock_combat_agent_factory as mock_combat_agent_factory
from acceptance.test_architect_reaction import archers as archers
from acceptance.test_spell_damage_riders import JUDGMENT, RIDERS, SPARK, resolve_step, rider_foe, settle_cast
from combat.test_spell_damage_lands import prepare_spell
from combat.test_spell_damage_lands import spell_fight as spell_fight
from voice_condition_fixtures import participant

import check_resolution_save
import combat_turn
from check_resolution import D20Roll

BOLT = "arcane_bolt"


@pytest.mark.parametrize("spell_id,condition,face", RIDERS)
async def test_killing_damage_does_not_write_a_condition(spell_fight, spell_id, condition, face):
    await prepare_spell(spell_fight, spell_id)
    await rider_foe(spell_fight, hp=1)
    await rider_foe(spell_fight, "bandit", foe_id="survivor")
    result, saved = await settle_cast(spell_fight, spell_id, face, extra=(defend("survivor"),))
    target = participant(saved, "foe")
    assert target.hp_current == 0 and target.is_fallen
    assert not target.conditions and result.get("condition_inflicted") != condition


async def test_spark_miss_writes_no_condition(spell_fight):
    result, state = await settle_cast(spell_fight, SPARK, 1)
    assert not result["hit"] and "condition_inflicted" not in result
    assert not participant(state, "foe").conditions


async def test_later_rider_spares_an_already_fallen_recipient(spell_fight):
    ctx = spell_fight
    first = ctx.userdata.player_id
    second = await add_player(ctx, "mage", (SPARK,))
    participant(ctx.userdata.combat_state, first).initiative = 20
    await rider_foe(ctx, hp=1)
    await rider_foe(ctx, "bandit", foe_id="survivor")
    packets, saved = await play(ctx, cast_spell(first, BOLT), cast_spell(second, SPARK), defend("survivor"), face=15)
    first_hit, second_hit = (receipt(packets, actor)["damage_result"] for actor in (first, second))
    assert first_hit["target_fallen"] and "no longer available" in second_hit["reason"]
    assert not participant(saved, "foe").conditions


def harmonic_save(face: int, *, passing_actor: str | None = None):
    roll_save = check_resolution_save.roll_participant_save

    def roll(target, attribute, dc, effect, **kwargs):
        if effect != "Harmonic Shield":
            return roll_save(target, attribute, dc, effect, **kwargs)
        fixed_face = 20 if target.id == passing_actor else face
        with patch.object(D20Roll, "roll", lambda die, rng=None: die.evaluate(fixed_face)):
            return roll_save(target, attribute, dc, effect, **kwargs)

    return patch.object(check_resolution_save, "roll_participant_save", side_effect=roll)


def harmonic_available(response):
    [reaction] = next(p for p in response["participants"] if p["id"] == "choir_zone")["automatic_reactions"]
    assert reaction["id"] == "Harmonic Shield"
    return reaction["available"]


@pytest.mark.parametrize("judgment_first", [False, True])
async def test_judgment_and_power_word_stun_preserve_the_con_resave(spell_fight, judgment_first, rolls):
    ctx = spell_fight
    judgment = ctx.userdata.player_id
    await prepare_spell(ctx, JUDGMENT)
    mage = await add_player(ctx, "mage", (STUN,))
    state = ctx.userdata.combat_state
    participant(state, judgment).initiative = 20 if judgment_first else 10
    participant(state, mage).initiative = 10 if judgment_first else 20
    await rider_foe(ctx, hp=70)
    await combat_turn.declare_phase(ctx, [cast_spell(judgment, JUDGMENT), cast_spell(mage, STUN), defend("foe")])
    with rolls({20: [1], 8: [1] * 8}):
        response = await resolve_step(ctx)
    damage = receipt(response["packets"], judgment)["damage_result"]
    expectation = "condition_inflicted" if judgment_first else "condition_already_held"
    assert damage[expectation] == "stunned"
    [instance] = participant(await reload(ctx), "foe").conditions
    assert (instance["source"], instance["duration"], instance["tick_save"]) == (STUN, None, "con")
    with rolls({20: [1]}):
        await _resolve_round(ctx)
    _, next_round = await play(ctx, defend(judgment), defend(mage))
    assert [condition["source"] for condition in participant(next_round, "foe").conditions] == [STUN]


async def test_stunned_riftbreaker_cannot_absorb(spell_fight, rolls):
    ctx = spell_fight
    caster = ctx.userdata.player_id
    await prepare_spell(ctx, JUDGMENT)
    mage = await add_player(ctx, "mage", ("arcane_magic_missile",))
    participant(ctx.userdata.combat_state, caster).initiative = 20
    await rider_foe(ctx, "hollow_riftbreaker", hp=70)
    await combat_turn.declare_phase(
        ctx, [cast_spell(caster, JUDGMENT), cast_spell(mage, "arcane_magic_missile"), defend("foe")]
    )
    with rolls({20: 1, 8: [1] * 8, 4: 3}):
        response = await resolve_step(ctx)
    packets = response["packets"]
    stunned = receipt(packets, caster)["damage_result"]
    assert stunned["condition_inflicted"] == "stunned"
    missile = receipt(packets, mage)
    assert "absorbed" not in missile and missile["damage_result"]["damage"] > 0
    assert participant(await reload(ctx), "foe").hp_current < stunned["target_hp_current"]


async def test_a_second_spark_refreshes_the_source_turn(spell_fight):
    ctx = spell_fight
    early = ctx.userdata.player_id
    late = await add_player(ctx, "mage", (SPARK,))
    participant(ctx.userdata.combat_state, early).initiative = 20
    await rider_foe(ctx)
    packets, after = await play(ctx, cast_spell(early, SPARK), cast_spell(late, SPARK), face=18)
    assert receipt(packets, early)["damage_result"]["condition_inflicted"] == "reactions_suppressed"
    assert receipt(packets, late)["damage_result"]["condition_inflicted"] == "reactions_suppressed"
    [condition] = participant(after, "foe").conditions
    assert condition["originating_participant_id"] == late
