"""Seasonal Attunement through the shipped spell, hostile turn and worker entry points."""

import json
from unittest.mock import AsyncMock

import pytest
from _unbound_path_fixtures import world as world
from _zhael_fate_fixtures import attack, defend, game_tools
from acceptance.test_spell_damage_commit_shipped import prepare_spell
from acceptance.test_spell_damage_commit_shipped import spell_fight as spell_fight
from test_encounter_facts_damage import GOBLIN, fight, goblin_strike
from test_patron_engine_aelora_craft import create, poll, prepare
from test_patron_engine_thyra_seasons import THYRA
from voice_condition_fixtures import participant

import combat_spell_save
import thyra_seasons
import world_season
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
    monkeypatch.setattr(world_season, "current_season", AsyncMock(return_value="summer"))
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
    with rolls({20: [1], 6: [2, 2, 3]}):
        result = await call("resolve_phase")

    assert loader.await_count == reads
    receipt = next(packet["cast"]["damage_result"] for packet in result["packets"] if packet["actor_id"] == pid)
    assert receipt["damage"] == damage


@pytest.mark.parametrize("seasonal_arcana,total,tier", [(False, 7, "partial"), (True, 8, "success")])
async def test_queued_crafting_reads_the_season_at_settlement(world, monkeypatch, seasonal_arcana, total, tier) -> None:
    clock = AsyncMock(return_value="spring")
    monkeypatch.setattr(world_season, "current_season", clock)
    if seasonal_arcana:
        monkeypatch.setitem(thyra_seasons.SKILL_SEASONS, "arcana", "autumn")
    await prepare(world, "wooden_club", "thyra", 0, 100)
    row = await create(world, "wooden_club")
    clock.return_value = "autumn"

    outcome, prompt, _ = await poll(world, row, 15)

    assert outcome["narrative_context"]["total"] == total
    assert outcome["tier"] == tier
    assert f"Outcome: {tier} (roll: 7, DC: 8)" in prompt


async def test_hollowed_echo_keeps_thyras_summer_critical_rider(world, monkeypatch, rolls) -> None:
    monkeypatch.setattr(world_season, "current_season", AsyncMock(return_value="summer"))
    async with fight(world, "mortaen", hollowed=True) as encounter:
        await encounter.round(goblin_strike(GOBLIN, encounter.ally), roll_scope=rolls({20: [15], 6: 5}))
        state = encounter.session.combat_state
        assert participant(state, encounter.ally).type == "temporary_hollowed"
        before = participant(state, encounter.hero).hp_current

        packets = await encounter.round(
            attack(encounter.ally, encounter.hero), roll_scope=rolls({20: [20], 4: 3, 6: 5, 8: 3})
        )

        receipt = next(packet for packet in packets if packet["actor_id"] == encounter.ally)
        assert (receipt["synergy_damage"], receipt["synergy_damage_type"]) == (4, "lightning")
        assert receipt["damage"] == 15
        assert participant(encounter.session.combat_state, encounter.hero).hp_current == before - 15
