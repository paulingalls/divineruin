import json
from collections.abc import AsyncIterator, Awaitable, Callable
from unittest.mock import patch
from uuid import uuid4

import asyncpg
import pytest
from acceptance.seeds import seed_player
from livekit.agents.llm import ToolContext, ToolError
from pack_files import town_location
from sample_fixtures import make_context

import db_activity_queries
from patron_action_tools import _record_patron_action_impl, record_patron_action
from patron_favor import get_patron_tier
from system_prompts import build_system_prompt

PRIOR = "2026-09-01T00:00:00+00:00"


SeedFavor = Callable[..., Awaitable[str]]


@pytest.fixture
async def seed_favor(dev_db_pool: asyncpg.Pool) -> AsyncIterator[SeedFavor]:
    player_ids: list[str] = []

    async def seed(level: int = 10, patron: str = "veythar") -> str:
        player_id = f"patron_action_{uuid4().hex}"
        player_ids.append(player_id)
        await seed_player(dev_db_pool, player_id=player_id, location_id=town_location())
        await dev_db_pool.execute(
            "UPDATE players SET data = jsonb_set(data, '{divine_favor}', $2::jsonb) WHERE player_id = $1",
            player_id,
            json.dumps(
                {"patron": patron, "level": level, "max": 100, "last_whisper_level": 3, "last_served_at": PRIOR}
            ),
        )
        return player_id

    yield seed

    await dev_db_pool.execute("DELETE FROM players WHERE player_id = ANY($1::text[])", player_ids)


async def invoke(player_id, action_id):
    context = make_context(player_id=player_id)
    published = []

    async def capture(room, event_type, payload, event_bus=None):
        committed = await db_activity_queries.get_divine_favor(player_id)
        assert committed is not None
        published.append((event_type, payload, committed["level"]))

    with patch("patron_action_tools.publish_game_event", capture):
        response = await _record_patron_action_impl(context, action_id)
    return json.loads(response), published, list(context.userdata.recent_events)


@pytest.mark.parametrize(
    "level,action_id,expected",
    [
        (99, "fixture_tended_lamp", 100),
        (2, "fixture_broke_lamp", 0),
        (38, "fixture_tended_lamp", 43),
        (41, "fixture_broke_lamp", 36),
    ],
)
async def test_clamps_and_reports_tier_crossings(seed_favor: SeedFavor, level, action_id, expected):
    player_id = await seed_favor(level, "fixture_wickwarden")
    response, published, _ = await invoke(player_id, action_id)
    assert response["amount_applied"] == expected - level
    assert response["previous_tier"] == get_patron_tier({"patron": "fixture_wickwarden", "level": level, "max": 100})
    assert response["tier"] == get_patron_tier({"patron": "fixture_wickwarden", "level": expected, "max": 100})
    assert published[0][1]["amount"] == expected - level
    assert published[0][2] == expected
    if level in (38, 41):
        assert response["previous_tier"] != response["tier"]


@pytest.mark.parametrize(
    "patron,level,action_id,error",
    [
        ("none", 10, "fixture_tended_lamp", "Unbound"),
        ("fixture_wickwarden", 10, "", "action_id"),
        ("fixture_wickwarden", 10, "defended_innocent", "not authored"),
        ("fixture_wickwarden", -1, "fixture_tended_lamp", "level"),
        ("fixture_wickwarden", 101, "fixture_broke_lamp", "level"),
    ],
)
async def test_refusal_does_not_write_or_publish(seed_favor: SeedFavor, patron, level, action_id, error):
    player_id = await seed_favor(level, patron)
    before = await db_activity_queries.get_divine_favor(player_id)
    context = make_context(player_id=player_id)
    published = []

    async def capture(*args, **kwargs):
        published.append((args, kwargs))

    with patch("patron_action_tools.publish_game_event", capture):
        with pytest.raises(ToolError, match=error):
            await _record_patron_action_impl(context, action_id)
    assert await db_activity_queries.get_divine_favor(player_id) == before
    assert published == []
    assert list(context.userdata.recent_events) == []


def test_openai_strict_schema_requires_one_string_id():
    parsed = ToolContext([record_patron_action]).parse_function_tools("openai", strict=True)
    assert len(parsed) == 1
    schema = parsed[0]["function"]["parameters"]
    assert schema["required"] == ["action_id"]
    assert schema["properties"] == {"action_id": {"type": "string"}}


def test_system_prompt_names_the_id_producer():
    assert 'favor action id from query_info(kind="patron"), call record_patron_action' in build_system_prompt("x")


@pytest.mark.parametrize("mechanical_first", [True, False])
async def test_immediate_and_mechanical_deeds_do_not_double_award(dev_db_pool, seed_favor: SeedFavor, mechanical_first):
    from patron_deeds import judge_pending_deeds, record_deed

    pid = await seed_favor(50, "kaelen")

    async def mechanical():
        async with dev_db_pool.acquire() as conn, conn.transaction():
            await record_deed(pid, "won_combat", conn=conn)

    if mechanical_first:
        await mechanical()
    response, published, _ = await invoke(pid, "won_combat")
    if not mechanical_first:
        await mechanical()
    assert response["amount_applied"] == 2 and response["level"] == 52
    assert len(published) == 1 and published[0][1]["amount"] == 2
    data = json.loads(await dev_db_pool.fetchval("SELECT data FROM players WHERE player_id=$1", pid))
    assert data["patron_deeds"] == {"won_combat": "awarded"}
    events = []
    async with dev_db_pool.acquire() as conn, conn.transaction():
        grant = await judge_pending_deeds(pid, conn=conn, pending_events=events)
    assert (grant, events) == (None, [])
    data = json.loads(await dev_db_pool.fetchval("SELECT data FROM players WHERE player_id=$1", pid))
    assert data["patron_deeds"] == {} and data["divine_favor"]["level"] == 52


async def test_repeated_immediate_actions_still_both_award(dev_db_pool, seed_favor: SeedFavor):
    pid = await seed_favor(50, "kaelen")
    for level in (52, 54):
        response, published, _ = await invoke(pid, "won_combat")
        assert response["amount_applied"] == 2 and response["level"] == level
        assert len(published) == 1 and published[0][1]["amount"] == 2 and published[0][2] == level
    data = json.loads(await dev_db_pool.fetchval("SELECT data FROM players WHERE player_id=$1", pid))
    assert data["divine_favor"]["level"] == 54
    assert data["patron_deeds"] == {"won_combat": "awarded"}
