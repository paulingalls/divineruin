# proof-family: world
"""Read the fixture region's sky through actual exploration sessions."""

import pytest
from _prompt_render_fixtures import text_instructions
from acceptance.first_episode_harness import episode, prepare_persisted_player
from aethos_clock_fixture import dial_instant

import db_content_queries
import world_regions

QUAY = "fixture_quay"
PASS = "fixture_crag_pass"
MIST = "Damp air smells of kelp."


@pytest.fixture
def mock_combat_agent_factory():
    yield


@pytest.mark.parametrize(("here", "there"), [(QUAY, PASS), (PASS, QUAY)])
async def test_only_the_queried_region_supplies_weather(
    livekit_server, reset_db_pool, tmp_path, set_aethos_clock, here, there
):
    async def prepare(player_id: str) -> None:
        await prepare_persisted_player(player_id, location=here)

    set_aethos_clock(dial_instant(8, day=1))
    async with episode(livekit_server, tmp_path, prepare=prepare, initial_agent="ExplorationAgent") as run:
        scene = await run.command("enter_location", {"location_id": here})
        local = await run.command("query_info", {"kind": "location", "target_id": here})
        remote = await run.command("query_info", {"kind": "location", "target_id": there})
        location = await db_content_queries.get_location(PASS)
        assert location is not None and location["open_sky"] is True
        instructions = text_instructions(run.session.current_agent)
        (warm,) = [line for line in instructions.splitlines() if line.startswith("SCENE —")]

        if here == QUAY:
            assert scene["location"]["weather"] == local["weather"] == MIST
            assert f" | weather: {MIST} |" in warm
            assert "weather" not in remote
        else:
            assert "weather" not in scene["location"]
            assert "weather" not in local
            assert " | weather:" not in warm
            assert remote["weather"] == MIST
            assert "Narrate the supplied weather." in instructions
            assert "weather shifts" not in instructions
        assert "weather" not in world_regions.catalog.require(location["region"])
