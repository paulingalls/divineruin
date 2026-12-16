"""Shipped Inner Fire pauses survive storage upgrades and reload."""

import json
from copy import deepcopy

import pytest
from acceptance.combat_harness_helpers import fresh_session
from acceptance.defensive_reactions_harness import defense_fight, player_row, reload_session
from acceptance.mawling_harness import MawlingHarness
from acceptance.test_architect_fight import WORKS
from acceptance.test_architect_fight import enter as enter_architect
from acceptance.test_encounter_participant_marks_migration import run_migration
from acceptance.test_paladin_oath_swear import patch_player
from acceptance.test_slippery_restrain import mock_combat_agent_factory as mock_combat_agent_factory
from acceptance.test_still_actions import reveal_and_wake
from acceptance.test_still_anchors import enter as enter_still
from livekit.agents.llm import ToolError

import architect_scene
import db_mutations
import db_queries
import still_scene

pytestmark = pytest.mark.pack_acceptance
KEY = "draethar_inner_fire"
LEGACY = "inner_fire_continuation"
MIGRATION = "103_inner_fire_continuation.sql"


@pytest.mark.parametrize("nested", [False, True], ids=["live", "checkpoint"])
@pytest.mark.parametrize("populated", [False, True], ids=["null", "pending"])
async def test_reload_names_the_old_key(reset_db_pool, rolls, nested, populated):
    async with defense_fight("mage", fate=True) as fight:
        if populated:
            await pause(fight, rolls)
        state = await fight.reload()
        data = state.to_dict()
        cursor = data.pop(LEGACY, None) or data["ability_records"].pop(KEY, None)
        assert (cursor is not None) == populated
        if nested:
            data["round_checkpoints"][0]["combat"][LEGACY] = cursor
        else:
            data[LEGACY] = cursor
        await db_mutations.save_combat_state(state.combat_id, data)
        with pytest.raises(ValueError, match=rf"{LEGACY}.*103"):
            await db_mutations.load_combat_state(state.combat_id)


async def pause(fight: MawlingHarness, rolls) -> dict:
    caster = fight.players[0]
    await patch_player(caster, race="draethar")
    with rolls({20: [5], 6: [4]}):
        held = await fight.command("activate", {"id": KEY})
    assert held["fate_offer"]["roller_id"] == caster
    assert held["fire_damage"] == 4
    return held


async def test_migrated_pause_resumes_with_original_burn_and_initializes_legacy_pockets(reset_db_pool, rolls):
    async with defense_fight("mage", fate=True) as fight:
        held = await pause(fight, rolls)
        caster = fight.players[0]
        state = await fight.reload()
        expected = state.to_dict()
        cursor = expected["ability_records"][KEY]
        assert cursor["player_id"] == caster and cursor["facts"]["fire_damage"] == held["fire_damage"]
        assert LEGACY not in expected

        def remove_pocket(image: dict) -> None:
            enemy = next(row for row in image["participants"] if row["id"] == fight.enemies[0])
            enemy.pop("carried_items")

        checkpoint = expected["round_checkpoints"][0]["combat"]
        # Archived input: ordinary round capture cannot run while a save is held.
        checkpoint["ability_records"][KEY] = deepcopy(cursor)
        remove_pocket(expected)
        remove_pocket(checkpoint)
        historical = deepcopy(expected)
        for image in (historical, historical["round_checkpoints"][0]["combat"]):
            image[LEGACY] = image["ability_records"].pop(KEY)

        await db_mutations.save_combat_state(state.combat_id, historical)
        await run_migration(fight.pool, MIGRATION)
        query = "SELECT data, xmin FROM combat_instances WHERE combat_id=$1"
        migrated = await fight.pool.fetchrow(query, state.combat_id)
        assert json.loads(migrated["data"]) == expected
        await run_migration(fight.pool, MIGRATION)
        assert await fight.pool.fetchrow(query, state.combat_id) == migrated

        fight.sd.combat_state = await db_mutations.load_combat_state(state.combat_id)
        await reload_session(fight)
        burned = await player_row(caster)
        with rolls({}):
            result = await fight.command("resolve_phase", {})
        assert result["fire_damage"] == held["fire_damage"]
        assert result["concentration_broken"] == "arcane_fly"
        final = await fight.reload()
        assert KEY not in final.ability_records
        assert caster in final.inner_fire_used_by
        player = await player_row(caster)
        assert (player["hp"], player["resonance"]) == (burned["hp"], burned["resonance"])
        enemy = final.get_participant(fight.enemies[0])
        assert enemy is not None and isinstance(enemy.carried_items, list)


async def test_failed_resume_keeps_the_saved_roll_and_retries_once(reset_db_pool, rolls, monkeypatch):
    async with defense_fight("mage", fate=True) as fight:
        await pause(fight, rolls)
        await reload_session(fight)
        before = await fight.snapshot()
        live = fight.sd.combat_state
        assert live is not None

        async def fail_save(*args, **kwargs):
            raise ToolError("Injected final save failure")

        with monkeypatch.context() as inject, rolls({}):
            inject.setattr(db_mutations, "save_combat_state", fail_save)
            refused = await fight.command("resolve_phase", {}, error=True)
        assert "Injected final save failure" in refused
        assert fight.sd.combat_state is live
        assert live.to_dict() == before[0]
        assert fight.sd.concentration.spell_id == "arcane_fly"
        assert await fight.snapshot() == before

        with rolls({}):
            settled = await fight.command("resolve_phase", {})
        assert settled["concentration_broken"] == "arcane_fly"
        assert KEY not in (await fight.reload()).ability_records


@pytest.mark.parametrize("scene", ["architect", "still"])
async def test_dormant_scene_reentry_migrates_the_null_key(reset_db_pool, scene):
    architect = scene == "architect"
    module = architect_scene if architect else still_scene
    location = WORKS if architect else "ashmark_still"
    fight = MawlingHarness()
    try:
        await fight.prepare((20,), companion=None, location=location)
        await (enter_architect(fight) if architect else reveal_and_wake(fight))
        await fight.command("end_combat", {"outcome": "fled"})
        player = fight.players[0]
        key = module.key(location)
        expected = module.read(await db_queries.get_player(player), location)
        assert expected is not None and expected["status"] == "dormant"
        historical = deepcopy(expected)
        historical["snapshot"][LEGACY] = None
        await db_mutations.set_player_flag(player, key, json.dumps(historical))
        await db_mutations.set_player_flag(player, "unrelated_flag", "unchanged")

        await run_migration(fight.pool, MIGRATION)
        row = await db_queries.get_player(player)
        assert row is not None
        assert module.read(row, location) == expected
        assert row["flags"]["unrelated_flag"] == "unchanged"
        await fresh_session(fight)
        await (enter_architect(fight) if architect else enter_still(fight))
    finally:
        await fight.close()
