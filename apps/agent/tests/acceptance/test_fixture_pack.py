"""A selected engine fixture reaches catalogs and seeded runtime readers."""

import json
import sys
from uuid import uuid4

import pytest
from acceptance.combat_harness_helpers import mock_combat_agent_factory as mock_combat_agent_factory
from acceptance.mawling_harness import MawlingHarness
from acceptance.test_creature_catalog import seed_content
from db_reset import reset_db_globals
from sample_fixtures import make_context

import combat_agent
import db
import db_mutations
import db_queries
import prompt_world
import scene_encounter_registry
from archetypes import get_archetype_chassis
from check_tools import check
from choice_tools import select
from creation_tools import push_creation_cards
from db_content_queries import get_all_locations, get_location
from movement_tools import move_player
from scene_encounter_registry_catalog import load_scene_encounters
from session_data import CreationState
from world_cultures import get_starting_location
from world_regions import region_ids


async def test_selected_pack_reaches_runtime_catalogs(fixture_pack: object) -> None:
    context = make_context()
    context.userdata.creation_state = CreationState()
    classes = json.loads(await push_creation_cards(context, "class"))
    deities = json.loads(await push_creation_cards(context, "deity"))
    assert [option["id"] for option in classes["options"]] == ["warrior", "rogue", "mage"]
    assert [option["id"] for option in deities["options"]] == ["kaelen"]
    assert get_archetype_chassis("mage").veil_ward is not None
    assert "fixture_isle" in region_ids()
    assert "greyvale" not in region_ids()
    assert get_starting_location("fixture_tidemenders") == "fixture_quay"
    exploration = prompt_world.prompts().exploration
    assert "The Bell of Spindle Isle" in exploration
    assert "[FIXTURE_BRINDLE, divine]" in exploration
    assert "describe the exits naturally in your DM voice." in exploration
    assert "When move_player returns blocked: true, narrate the obstruction dramatically." in exploration
    assert "call move_player for each step. Compress intermediate locations" in exploration


async def test_selected_pack_seeds_location_reader(
    fixture_pack: object, fresh_migrated_db: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DATABASE_URL", fresh_migrated_db)
    monkeypatch.setenv("CONTENT_CACHE_PREFIX", f"fixture-pack:{uuid4()}:")
    monkeypatch.setenv("SEED_PRODUCTION", "0")
    await reset_db_globals()
    try:
        await seed_content.main()
        locations = await get_all_locations()
        cave = locations["fixture_cave"]
        assert cave["corruption_level"] == 2
        assert cave["exits"]["up"]["destination"] == "fixture_path"
        assert await get_location("fixture_cave") == cave
        assert await get_location("accord_market_square") is None
    finally:
        await db.close_all()


async def test_fixture_combat_completes_without_scene_roles(reset_db_pool: str) -> None:
    assert "lost_scout_combat" not in sys.modules
    await load_scene_encounters()
    assert scene_encounter_registry.installed() == {}
    fight = MawlingHarness()
    try:
        await fight.prepare((3,), companion=None, location="fixture_cave")
        entry = await fight.command("enter_mode", {"mode": "combat", "encounter_id": "fixture_bell_encounter"})
        state = await fight.reload()
        await fight.command(
            "declare_phase",
            {"declarations": [{"kind": "defend", "actor_id": actor.id, "reshape": []} for actor in state.participants]},
        )
        receipts = [entry]
        for _ in range(4):
            receipts.append(await fight.command("resolve_phase", {}))
            if (await fight.reload()).round_number > state.round_number:
                break
        assert (await fight.reload()).round_number == state.round_number + 1
        end = await fight.command("end_combat", {"outcome": "fled"})
        assert end["first_episode"] is None
        receipts.append(end)
        assert all("scene_residue" not in receipt for receipt in receipts)
        assert await db_mutations.load_combat_state(state.combat_id) is None
        player = await db_queries.get_player(fight.players[0])
        assert player is not None and "lost_scout" not in player.get("flags", {})
        assert "lost_scout_combat" not in sys.modules
    finally:
        await fight.close()


async def test_fixture_exploration_loads_no_scout_roles(reset_db_pool: str, rolls) -> None:
    def assert_no_scout_modules() -> None:
        assert not [name for name in sys.modules if name.startswith("lost_scout_")]

    assert combat_agent.__name__ in sys.modules
    assert_no_scout_modules()
    await load_scene_encounters()
    assert scene_encounter_registry.installed() == {}

    walk = MawlingHarness()
    try:
        await walk.prepare((5,), companion=None, location="fixture_quay", tools=(check, select, move_player))
        with rolls({20: [19]}):
            discovery = await walk.command(
                "check",
                {
                    "roll": {
                        "kind": "discover",
                        "skill": "perception",
                        "target": "piling",
                        "synergy_context": "none",
                        "hearing_only": False,
                    }
                },
            )
        assert_no_scout_modules()
        assert discovery["element_id"] == "fixture_tide_notches"
        assert "guaranteed_discovery" not in discovery

        choice = await walk.command("select", {"choice_id": "warrior_identity", "option": "warrior_battle_master"})
        assert_no_scout_modules()
        assert choice["chosen"] == "warrior_battle_master"

        npc = await walk.command("query_info", {"kind": "npc", "target_id": "fixture_guide"})
        assert_no_scout_modules()
        assert npc["name"] == "Neri" and npc["knowledge"] == ["The cave bell hums at low tide."]
        assert "report_action" not in npc

        scene = await walk.command("enter_location", {"location_id": "fixture_quay"})
        assert_no_scout_modules()
        assert scene["location"]["id"] == "fixture_quay" and scene["scene_encounters"] == {}

        arrival = await walk.command("move_player", {"destination_id": "fixture_path"})
        assert_no_scout_modules()
        assert arrival["location"]["id"] == "fixture_path"
        player = await db_queries.get_player(walk.players[0])
        assert player is not None
        assert player["location_id"] == "fixture_path"
        assert player["specialization"] == "warrior_battle_master"
        assert player["flags"]["fixture_tide_notches.discovered"] is True
        assert "lost_scout" not in player["flags"]
    finally:
        await walk.close()
