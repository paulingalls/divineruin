"""A selected engine fixture reaches catalogs and seeded runtime readers."""

import json
from uuid import uuid4

import pytest
from acceptance.test_creature_catalog import seed_content
from db_reset import reset_db_globals
from sample_fixtures import make_context

import db
import prompt_world
from archetypes import get_archetype_chassis
from creation_tools import push_creation_cards
from db_content_queries import get_all_locations, get_location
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
