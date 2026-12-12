import json
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import datetime
from unittest.mock import patch
from uuid import uuid4

import asyncpg
import pytest
from acceptance.seeds import seed_player
from livekit.agents.llm import ToolContext, ToolError
from sample_fixtures import make_context

import db_activity_queries
import event_types as E
from _gods_content import load_gods
from patron_action_tools import _record_patron_action_impl, record_patron_action
from patron_favor import get_patron_tier
from system_prompts import build_system_prompt

pytestmark = pytest.mark.shipped_pack_pending

VEYTHAR = next(god for god in load_gods() if god["god_id"] == "veythar")
ACTIONS = VEYTHAR["favor_actions"]["positive"] + VEYTHAR["favor_actions"]["negative"]
PRIOR = "2026-09-01T00:00:00+00:00"


SeedFavor = Callable[..., Awaitable[str]]


@pytest.fixture
async def seed_favor(dev_db_pool: asyncpg.Pool) -> AsyncIterator[SeedFavor]:
    player_ids: list[str] = []

    async def seed(level: int = 10, patron: str = "veythar") -> str:
        player_id = f"patron_action_{uuid4().hex}"
        player_ids.append(player_id)
        await seed_player(dev_db_pool, player_id=player_id)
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


def test_veythar_authors_eight_actions():
    assert len(ACTIONS) == 8


@pytest.mark.parametrize("row", ACTIONS, ids=lambda row: row["action"])
async def test_each_authored_action_persists_and_publishes_real_delta(dev_db_pool, seed_favor: SeedFavor, row):
    player_id = await seed_favor()
    response, published, recent = await invoke(player_id, row["action"])
    expected = max(0, min(10 + row["amount"], 100))
    stored = await db_activity_queries.get_divine_favor(player_id)
    assert stored is not None
    assert stored["level"] == expected
    journal = await dev_db_pool.fetchval("SELECT data->'patron_deeds' FROM players WHERE player_id=$1", player_id)
    assert json.loads(journal) == {row["action"]: "awarded"}
    assert response == {
        "action_id": row["action"],
        "amount_applied": expected - 10,
        "level": expected,
        "max": 100,
        "previous_tier": get_patron_tier({"patron": "veythar", "level": 10, "max": 100}),
        "tier": get_patron_tier(stored),
    }
    assert len(published) == 1
    event_type, payload, committed_level = published[0]
    assert event_type == E.DIVINE_FAVOR_CHANGED and committed_level == expected
    assert payload == {
        "new_level": expected,
        "previous_level": 10,
        "patron_id": "veythar",
        "last_whisper_level": 3,
        "amount": expected - 10,
        "requested_amount": row["amount"],
        "reason": f"Patron action '{row['action']}'",
        "max": 100,
        "player_id": player_id,
    }
    if row["amount"] > 0:
        assert datetime.fromisoformat(stored["last_served_at"]) > datetime.fromisoformat(PRIOR)
    else:
        assert stored["last_served_at"] == PRIOR
    assert recent == [f"Patron action '{row['action']}' (veythar): favor {expected - 10:+d}"]


@pytest.mark.parametrize(
    "level,action_id,expected",
    [
        (99, "solved_puzzle", 100),
        (2, "destroyed_knowledge", 0),
        (38, "solved_puzzle", 43),
        (41, "destroyed_knowledge", 36),
    ],
)
async def test_clamps_and_reports_tier_crossings(seed_favor: SeedFavor, level, action_id, expected):
    player_id = await seed_favor(level)
    response, published, _ = await invoke(player_id, action_id)
    assert response["amount_applied"] == expected - level
    assert response["previous_tier"] == get_patron_tier({"patron": "veythar", "level": level, "max": 100})
    assert response["tier"] == get_patron_tier({"patron": "veythar", "level": expected, "max": 100})
    assert published[0][1]["amount"] == expected - level
    assert published[0][2] == expected
    if level in (38, 41):
        assert response["previous_tier"] != response["tier"]


@pytest.mark.parametrize(
    "patron,level,action_id,error",
    [
        ("none", 10, "solved_puzzle", "Unbound"),
        ("veythar", 10, "", "action_id"),
        ("veythar", 10, "defended_innocent", "not authored"),
        ("veythar", -1, "solved_puzzle", "level"),
        ("veythar", 101, "destroyed_knowledge", "level"),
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
