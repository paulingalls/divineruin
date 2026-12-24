"""Seasonal Attunement through the shipped spell, hostile turn and worker entry points."""

import json
from datetime import timedelta
from unittest.mock import AsyncMock, patch

import pytest
from _kismet_fate_fixtures import attack, defend, game_tools
from _kismet_fate_skills_fixtures import FATE, SKILL
from _kismet_fate_skills_fixtures import party as party
from _patron_engine_fixtures import configure
from _unbound_path_fixtures import world as world
from acceptance.test_spell_damage_commit_shipped import prepare_spell
from acceptance.test_spell_damage_commit_shipped import spell_fight as spell_fight
from aethos_clock_fixture import season_clock
from sample_fixtures import published_payloads
from test_encounter_facts_damage import GOBLIN, fight, goblin_strike
from test_patron_engine_kindra_craft import create, poll, prepare
from test_patron_engine_thyra_seasons import THYRA
from voice_condition_fixtures import participant

import aethos_clock
import combat_spell_save
import thyra_seasons
from combat_turn import declare_phase, resolve_phase

pytestmark = pytest.mark.pack_acceptance


@pytest.mark.parametrize(
    "spell_id,choice,reads,damage",
    [
        ("arcane_elemental_burst", "cold", 0, 7),
        ("arcane_fireball", "", 1, 8),
        ("arcane_lightning_bolt", "", 1, 8),
    ],
)
async def test_save_damage_loads_the_caster_only_for_matching_components(
    spell_fight, dev_db_pool, monkeypatch, rolls, spell_id, choice, reads, damage
) -> None:
    session = spell_fight.userdata
    pid = session.player_id
    await dev_db_pool.execute(
        "UPDATE players SET data=jsonb_set(data, '{divine_favor}', $2::jsonb) WHERE player_id=$1",
        pid,
        json.dumps(THYRA),
    )
    await prepare_spell(spell_fight, spell_id)
    state = session.combat_state
    participant(state, pid).attributes = {}
    state.spatial["positions"]["foe"]["x"] = 40
    load_player = combat_spell_save.attack_player

    async def read_caster(caster, *, queries, conn) -> dict | None:
        assert caster.id == pid and conn.is_in_transaction()
        return await load_player(caster, queries=queries, conn=conn)

    loader = AsyncMock(wraps=read_caster)
    monkeypatch.setattr(combat_spell_save, "attack_player", loader)
    call = game_tools(session, declare_phase, resolve_phase)
    await call(
        "declare_phase",
        declarations=[
            {**defend(pid), "kind": "ability", "action": spell_id, "targets": ["foe"], "argument_type": choice},
            defend("foe"),
        ],
    )
    with season_clock("summer"), rolls({20: [1], 6: [2, 2, 3]}):
        result = await call("resolve_phase")

    assert loader.await_count == reads
    receipt = next(packet["cast"]["damage_result"] for packet in result["packets"] if packet["actor_id"] == pid)
    assert receipt["damage"] == damage


@pytest.mark.parametrize("seasonal_arcana,total,tier", [(False, 7, "partial"), (True, 8, "success")])
async def test_queued_crafting_reads_the_season_at_settlement(world, monkeypatch, seasonal_arcana, total, tier) -> None:
    if seasonal_arcana:
        monkeypatch.setitem(thyra_seasons.SKILL_SEASONS, "arcana", "autumn")
    await prepare(world, "wooden_club", "thyra", 0, 100)
    with season_clock("spring"):
        row = await create(world, "wooden_club")

    with season_clock("autumn"):
        outcome, prompt, _ = await poll(world, row, 15)

    assert outcome["narrative_context"]["total"] == total
    assert outcome["tier"] == tier
    assert f"Outcome: {tier} (roll: 7, DC: 8)" in prompt


async def test_hollowed_echo_keeps_thyras_summer_critical_rider(world, rolls) -> None:
    async with fight(world, "mortaen", hollowed=True) as encounter:
        await encounter.round(goblin_strike(GOBLIN, encounter.ally), roll_scope=rolls({20: [15], 6: 5}))
        state = encounter.session.combat_state
        assert participant(state, encounter.ally).type == "temporary_hollowed"
        before = participant(state, encounter.hero).hp_current

        with season_clock("summer"):
            packets = await encounter.round(
                attack(encounter.ally, encounter.hero), roll_scope=rolls({20: [20], 4: 3, 6: 5, 8: 3})
            )

        receipt = next(packet for packet in packets if packet["actor_id"] == encounter.ally)
        assert (receipt["synergy_damage"], receipt["synergy_damage_type"]) == (4, "lightning")
        assert receipt["damage"] == 15
        assert participant(encounter.session.combat_state, encounter.hero).hp_current == before - 15


async def test_held_insight_keeps_autumn_modifier_at_winter_dawn(world, party) -> None:
    call, _ = party
    await configure(world, "thyra", "mage", index=1, conditions=[], divine_favor=THYRA)
    skill = {**SKILL, "skill": "insight"}
    dawn = aethos_clock.aethos_dawn(22)
    with world.rolls({20: [11, 11]}):
        with patch.object(aethos_clock, "now", return_value=dawn - timedelta(microseconds=1)):
            held = (await call(1, "check", roll=skill))["fate_offer"]
        with patch.object(aethos_clock, "now", return_value=dawn):
            kept = await call(0, "activate", id=FATE, offer_id=held["offer_id"], keep="original")
            fresh = (await call(1, "check", roll=skill))["fate_offer"]
    [dice] = [event for event in published_payloads(world.ctx.userdata.room) if event.get("roll_type") == "skill_check"]
    assert (kept["modifier"], kept["total"], dice["modifier"]) == (1, 12, 1)
    assert fresh["total"] == fresh["die"] == 11
