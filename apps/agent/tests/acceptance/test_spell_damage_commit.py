# proof-family: combat
"""Damage casts commit Hollow destruction and roll back HP with Focus atomically."""

import json
from copy import deepcopy
from dataclasses import asdict
from unittest.mock import AsyncMock

import pytest
from _hollow_resonance_fixtures import hollow
from acceptance._capstone_helpers import _enemy, _resolve_round
from acceptance._catalog_cutover_helpers import started as started
from combat.test_area_spell_recipients import add_enemies
from combat.test_area_spell_recipients import area_party as area_party
from combat.test_spell_damage_lands import declare_spell, load_combat, prepare_spell, saved_player
from combat.test_spell_damage_lands import spell_fight as spell_fight
from voice_condition_fixtures import participant

import combat_hollow_death
import db
import db_mutations


@pytest.fixture
async def dev_db_pool(reset_db_pool):
    return await db.get_pool()


@pytest.mark.parametrize("spell_id", ["arcane_bolt", "arcane_magic_missile"])
async def test_spell_destroyed_hollow_receipt_and_resonance_persist_once(spell_fight, spell_id, monkeypatch, rolls):
    ctx = spell_fight
    await prepare_spell(ctx, spell_id)
    state = ctx.userdata.combat_state
    target = hollow("foe")
    target.hp_current = 1
    state.participants[1] = target
    survivor = _enemy("survivor", 100)
    state.participants.append(survivor)
    state.initiative_order.append(survivor.id)
    from voice_condition_fixtures import place_actors

    place_actors(state)
    death = AsyncMock(wraps=combat_hollow_death.accrue_death)
    monkeypatch.setattr(combat_hollow_death, "accrue_death", death)
    await declare_spell(ctx, spell_id)
    script = {20: [15], 6: [3, 4]} if spell_id == "arcane_bolt" else {4: 1}
    with rolls(script):
        result = await _resolve_round(ctx)
    cast = next(p["cast"] for p in result["packets"] if p["actor_id"] == ctx.userdata.player_id)
    loaded = await load_combat(state.combat_id)
    victim = participant(loaded, "foe")
    assert victim.hp_current == 0 and victim.is_dead and victim.is_fallen and victim.hollow_death_resolved
    death.assert_awaited_once()
    assert target.hollow is not None
    total = cast["resonance_generated"] + target.hollow["resonance_on_death"] - 1
    player = await saved_player(ctx.userdata.player_id)
    assert player["resonance"]["current"] == ctx.userdata.resonance.current == max(0, total)
    ctx.userdata.combat_state = loaded
    import combat_turn
    from declaration_payloads import DefendDecl

    await combat_turn.declare_phase(ctx, [DefendDecl(reshape=[], kind="defend", actor_id=ctx.userdata.player_id)])
    await _resolve_round(ctx)
    death.assert_awaited_once()
    assert ctx.userdata.resonance.current == max(0, total - 1)


async def test_last_hollow_spell_kill_ends_normally(spell_fight, rolls):
    ctx = spell_fight
    state = ctx.userdata.combat_state
    target = hollow("foe")
    target.hp_current = 1
    state.participants[1] = target
    await declare_spell(ctx)
    with rolls({20: [15], 6: [3, 4]}):
        result = await _resolve_round(ctx)
    assert json.loads(result[1])["outcome"] == "victory"
    assert ctx.userdata.combat_state is None
    assert await db_mutations.load_combat_state(state.combat_id) is None


@pytest.mark.parametrize("spell_id", ["arcane_magic_missile", "arcane_fireball"])
async def test_paid_damage_rolls_back_hp_focus_and_events_then_retries_once(area_party, monkeypatch, spell_id):
    ctx, (ally, beside) = area_party
    spell = await prepare_spell(ctx, spell_id)
    await add_enemies(ctx, {"foe": (40, 0, 0), "second": (60, 0, 0), ally: (40, 10, 0), beside: (61, 0, 0)})
    await declare_spell(ctx, spell.id)
    state = deepcopy(ctx.userdata.combat_state.to_dict())
    player = await saved_player(ctx.userdata.player_id)
    ally_before = await saved_player(ally)
    mirrors = asdict(ctx.userdata.party)
    ctx.userdata.room.local_participant.publish_data.reset_mock()
    original = db_mutations.save_combat_state
    observed = []

    async def fail_after_write(combat_id, data, *, conn=None):
        await original(combat_id, data, conn=conn)
        written = await load_combat(combat_id, conn=conn)
        changed = await saved_player(ctx.userdata.player_id, conn=conn)
        assert participant(written, "foe").hp_current < 100
        if spell_id == "arcane_fireball":
            assert participant(written, "second").hp_current < 100
            assert participant(written, ally).hp_current < 28
            assert (await saved_player(ally, conn=conn))["hp"]["current"] == participant(written, ally).hp_current
        assert changed["focus"]["current"] == player["focus"]["current"] - spell.focus_cost
        observed.append(True)
        raise RuntimeError("injected after damage and Focus writes")

    with monkeypatch.context() as fault:
        fault.setattr(db_mutations, "save_combat_state", fail_after_write)
        with pytest.raises(RuntimeError, match="injected after damage"):
            await _resolve_round(ctx)
    assert observed == [True]
    assert await saved_player(ally) == ally_before
    assert (await load_combat(state["combat_id"])).to_dict() == state
    assert await saved_player(ctx.userdata.player_id) == player
    assert ctx.userdata.combat_state.to_dict() == state and asdict(ctx.userdata.party) == mirrors
    ctx.userdata.room.local_participant.publish_data.assert_not_called()
    result = await _resolve_round(ctx)
    cast = next(p["cast"] for p in result["packets"] if p["actor_id"] == ctx.userdata.player_id)
    loaded = await load_combat(state["combat_id"])
    covered = {"foe", "second", ally} if spell_id == "arcane_fireball" else {"foe"}
    assert {damage["target_id"] for damage in cast["damage_results"]} == covered
    for damage in cast["damage_results"]:
        target_id = damage["target_id"]
        before_hp = next(p["hp_current"] for p in state["participants"] if p["id"] == target_id)
        assert participant(loaded, target_id).hp_current == before_hp - damage["damage"]
    assert (await saved_player(ctx.userdata.player_id))["focus"]["current"] == player["focus"][
        "current"
    ] - spell.focus_cost
    assert ctx.userdata.room.local_participant.publish_data.called
