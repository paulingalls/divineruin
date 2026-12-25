# proof-family: world
"""Walk each shipped quest's authored meeting and stable prerequisite boundary."""

import json
from uuid import uuid4

import pytest
from _kismet_fate_fixtures import game_tools
from acceptance._seed_snapshot import local_release as local_release
from acceptance.seeds import seed_player
from livekit.agents.llm import ToolError
from quest_fixtures import stored_quest_progress
from sample_fixtures import make_context

import db
import db_mutations
import db_quest_queries
from hollowed_hallucinations import HallucinationSelections
from movement_tools import move_player
from query_tools import query_info
from quest_tools import update_quest
from warm_layer import gather_warm_layer

pytestmark = pytest.mark.pack_acceptance

MAIN = "greyvale_anomaly"
MARKET = "accord_market_square"
HALL = "accord_guild_hall"
ROAD = "greyvale_south_road"
TOWN = "millhaven"
DOCK = "accord_dockside"
STARTS = {
    MAIN: ("guildmaster_torin", [HALL], None),
    "investigate_aldric": ("elder_yanna", [ROAD, TOWN], "stage_2_gather_intel"),
    "defend_millhaven": ("elder_yanna", [ROAD, TOWN], "stage_3_first_contact"),
    "emris_research": ("scholar_emris", [DOCK], "stage_5_return"),
}


@pytest.fixture
async def journey(reset_db_pool, local_release, set_aethos_clock, monkeypatch):
    monkeypatch.setenv("CONTENT_CACHE_PREFIX", f"quest-start-{uuid4().hex}:")
    pool = await db.get_pool()
    player = "shipped_quest_start"
    set_aethos_clock(12)
    await seed_player(pool, player_id=player, location_id=MARKET)
    session = make_context(player, location_id=MARKET).userdata
    call = game_tools(session, move_player, query_info, update_quest)
    yield pool, player, session, call
    await pool.execute("DELETE FROM public.players WHERE player_id=$1", player)


@pytest.mark.parametrize("quest_id", STARTS)
async def test_authored_meeting_offers_and_starts_quest(journey, set_aethos_clock, quest_id):
    pool, player, session, call = journey
    assert {row["id"] for row in await pool.fetch("SELECT id FROM quests")} == STARTS.keys()
    giver, route, threshold = STARTS[quest_id]
    for place in route:
        assert (await call("move_player", destination_id=place))["moved"]
    if threshold is not None:
        row = json.loads(await pool.fetchval("SELECT data FROM quests WHERE id=$1", MAIN))
        index = next(i for i, stage in enumerate(row["stages"]) if stage["id"] == threshold)
        await db_mutations.set_player_quest(player, MAIN, await stored_quest_progress(MAIN, index))
    else:
        set_aethos_clock(22)
        with pytest.raises(ToolError, match="Guildmaster Torin"):
            await call("update_quest", quest_id=quest_id, new_stage_id=0)
        assert await db_quest_queries.get_player_quest(player, quest_id) is None
        assert "quest_offers" not in await call("query_info", kind="npc", target_id=giver)
        warm = await gather_warm_layer(session, player, object(), HallucinationSelections())
        assert warm is not None and f"({quest_id})" not in warm.text
        set_aethos_clock(12)
        warm = await gather_warm_layer(session, player, object(), HallucinationSelections())
        assert warm is not None and f"({quest_id})" in warm.text
    await accept_offer(pool, player, call, giver, quest_id)


async def accept_offer(pool, player, call, giver, quest_id):
    quest = json.loads(await pool.fetchval("SELECT data FROM quests WHERE id=$1", quest_id))
    npc = await call("query_info", kind="npc", target_id=giver)
    offer = next(offer for offer in npc["quest_offers"] if offer["id"] == quest_id)
    assert offer == {"id": quest_id, "name": quest["name"]}
    assert (await call("update_quest", quest_id=offer["id"], new_stage_id=0))["new_stage"] == 0
    progress = await db_quest_queries.get_player_quest(player, quest_id)
    assert progress is not None and progress["stage_id"] == quest["stages"][0]["id"]


@pytest.mark.parametrize("quest_id", [quest for quest in STARTS if quest != MAIN])
@pytest.mark.parametrize("reordered", [False, True])
async def test_prerequisite_boundary_uses_stable_stage_id(journey, quest_id, reordered):
    pool, player, _, call = journey
    giver, route, threshold = STARTS[quest_id]
    for place in route:
        assert (await call("move_player", destination_id=place))["moved"]
    original = await pool.fetchval("SELECT data FROM quests WHERE id=$1", MAIN)
    main = json.loads(original)
    stages = main["stages"]
    index = next(i for i, stage in enumerate(stages) if stage["id"] == threshold)
    if reordered:
        target = stages.pop(index)
        stages.reverse()
        index = 4
        stages.insert(index, target)
        await pool.execute("UPDATE quests SET data=$2::jsonb WHERE id=$1", MAIN, json.dumps(main))
    try:
        await db_mutations.set_player_quest(player, MAIN, await stored_quest_progress(MAIN, index - 1))
        npc = await call("query_info", kind="npc", target_id=giver)
        assert quest_id not in [offer["id"] for offer in npc.get("quest_offers", [])]
        with pytest.raises(ToolError, match=r"^The time for this quest has not come yet\.$"):
            await call("update_quest", quest_id=quest_id, new_stage_id=0)
        assert await db_quest_queries.get_player_quest(player, quest_id) is None
        for position in range(index, min(index + 2, len(stages))):
            await db_mutations.set_player_quest(player, MAIN, await stored_quest_progress(MAIN, position))
            await accept_offer(pool, player, call, giver, quest_id)
            await pool.execute("DELETE FROM public.player_quests WHERE player_id=$1 AND quest_id=$2", player, quest_id)
        await db_mutations.set_player_quest(
            player, MAIN, await stored_quest_progress(MAIN, len(stages), status="completed")
        )
        await accept_offer(pool, player, call, giver, quest_id)
    finally:
        if reordered:
            await pool.execute("UPDATE quests SET data=$2::jsonb WHERE id=$1", MAIN, original)
