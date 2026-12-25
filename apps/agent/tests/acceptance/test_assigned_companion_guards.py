# proof-family: npc-dispatch
"""Exercise assignment diagnostics through authenticated HTTP."""

import asyncio
from collections import deque
from collections.abc import AsyncIterator, Iterator
from uuid import uuid4

import httpx
import pytest
from acceptance._server import start_server
from acceptance.errand_dispatch_harness import authorization, dispatch_http, dispatch_voice, errand_params
from acceptance.seeds import seed_player
from livekit.agents import ToolError

import db
from db_mutations_divine import create_god_whisper


@pytest.fixture(scope="module")
def logged_server(migrated_db: str) -> Iterator[tuple[str, deque[str]]]:
    logs: deque[str] = deque(maxlen=300)
    for server in start_server(migrated_db, log_tail=logs):
        yield server["base_url"], logs


@pytest.fixture
async def assignment_server(
    logged_server: tuple[str, deque[str]],
) -> AsyncIterator[tuple[dict[str, str], httpx.AsyncClient, deque[str]]]:
    base_url, logs = logged_server
    async with httpx.AsyncClient(base_url=base_url, timeout=10) as client:
        yield {"base_url": base_url}, client, logs


async def catchup(client: httpx.AsyncClient, player_id: str) -> list[dict]:
    response = await client.get("/api/catchup", headers=authorization(player_id))
    assert response.status_code == 200, response.text
    items = response.json()["items"]
    assert all(item["type"] != "companion_idle" for item in items)
    return items


def diagnostic(player_id: str) -> str:
    return f"Player {player_id} has no valid assigned companion stamp"


async def await_diagnostic(logs: deque[str], player_id: str) -> None:
    async with asyncio.timeout(3):
        while not any(diagnostic(player_id) in line for line in list(logs)):
            await asyncio.sleep(0.01)


@pytest.mark.parametrize(
    "companion, refused",
    [
        (None, False),
        ('{"assigned_id":null}', False),
        ('{"assigned_id":""}', False),
        ('{"assigned_id":42}', False),
        ('"old companion shape"', False),
        (None, True),
    ],
    ids=["absent", "null", "empty", "number", "scalar-object", "refused"],
)
async def test_classed_bad_stamp_fails_dispatch(assignment_server, reset_db_pool, companion, refused):
    server, _, _ = assignment_server
    pool = await db.get_pool()
    player_id = f"guard_{uuid4().hex}"
    await seed_player(pool, player_id=player_id, class_="mage")
    await pool.execute(
        """UPDATE players SET data = (data - 'companion') ||
            CASE WHEN $2::jsonb IS NULL THEN '{}'::jsonb ELSE jsonb_build_object('companion', $2::jsonb) END
            || jsonb_build_object('flags', $3::jsonb) WHERE player_id = $1""",
        player_id,
        companion,
        '{"companion_refusal":{"kind":"hard","companion_id":"fixture_rook"}}' if refused else '{"companion_met":true}',
    )
    response = await dispatch_http(server, player_id, errand_params("fixture_rook", "scout", "fixture_cave"))
    assert response.status_code == 500, response.text
    assert response.json()["error"] == diagnostic(player_id)
    if not refused:
        with pytest.raises(ToolError, match="Cannot dispatch an errand: Player has no valid assigned companion stamp"):
            await dispatch_voice(player_id, errand_params("fixture_rook", "scout", "fixture_cave"))
    assert not await pool.fetchval("SELECT EXISTS(SELECT 1 FROM async_activities WHERE player_id=$1)", player_id)


async def test_classless_omission_is_quiet_and_classed_omission_is_diagnosed(assignment_server, reset_db_pool):
    server, client, logs = assignment_server
    pool = await db.get_pool()
    classless = f"guard_{uuid4().hex}"
    classed = f"guard_{uuid4().hex}"
    await pool.execute("INSERT INTO players (player_id, data) VALUES ($1, '{}')", classless)
    response = await dispatch_http(server, classless, errand_params("fixture_rook", "scout", "fixture_cave"))
    assert response.status_code == 400, response.text
    assert response.json()["error"] == "Player has no class; cannot dispatch an errand"
    await catchup(client, classless)

    await seed_player(pool, player_id=classed, class_="mage")
    await pool.execute("UPDATE players SET data = data - 'companion' WHERE player_id = $1", classed)
    await catchup(client, classed)
    await await_diagnostic(logs, classed)
    assert not any(classless in line and "companion resolution failed" in line for line in list(logs))


async def test_missing_assignment_diagnostic_keeps_actionable_feed_item(assignment_server, reset_db_pool):
    _, client, logs = assignment_server
    pool = await db.get_pool()
    player_id = f"guard_{uuid4().hex}"
    await seed_player(pool, player_id=player_id, class_="mage")
    whisper_id = await create_god_whisper(
        player_id, {"deity_id": "kaelen", "status": "pending", "narration_text": "I heard you."}
    )
    await pool.execute("UPDATE players SET data = data - 'companion' WHERE player_id = $1", player_id)
    items = await catchup(client, player_id)
    assert any(item["id"] == whisper_id and item["type"] == "god_whisper" for item in items)
    await await_diagnostic(logs, player_id)
