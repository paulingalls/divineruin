"""HTTP and row helpers for the async activity shape acceptance tests."""

import json
from collections import deque
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import pytest
from acceptance._server import mint_server_jwt, start_server

import db
from db_activity_queries import get_activity, get_due_activities
from db_content_queries import get_npc
from world_schema import ContentSchemaError

ACTIVITIES = "/api/activities"
CATCHUP = "/api/catchup"
TEMPLATES = "/api/activity-templates"
SLOT_MIGRATION = Path(__file__).resolve().parents[4] / "scripts/migrations/093_backfill_activity_slots.sql"


@pytest.fixture(scope="module")
def server(migrated_db: str) -> Iterator[tuple[dict[str, str], deque[str]]]:
    log: deque[str] = deque(maxlen=200)
    for app in start_server(migrated_db, log_tail=log):
        yield app, log


async def request(app: dict[str, str], player: str, path: str, decision: str | None = None) -> httpx.Response:
    async with httpx.AsyncClient(base_url=app["base_url"], timeout=10) as client:
        headers = {"Authorization": f"Bearer {mint_server_jwt(player_id=player)}"}
        if decision is None:
            return await client.get(path, headers=headers)
        return await client.post(path, headers=headers, json={"decision_id": decision})


async def save(activity_id: str, data: dict) -> None:
    pool = await db.get_pool()
    await pool.execute("UPDATE async_activities SET data=$2 WHERE id=$1", activity_id, json.dumps(data))


async def assert_invalid_field(
    server: tuple[dict[str, str], deque[str]], player: str, row: dict, field: str, *, null: bool = False
) -> None:
    app, log = server
    activity_id = row["id"]
    data = {key: value for key, value in row.items() if key not in ("id", "player_id")}
    corrupted = dict(data)
    if null:
        corrupted[field] = None
    else:
        del corrupted[field]
    await save(activity_id, corrupted)
    try:
        diagnostic = f"{activity_id}: /{field}"
        with pytest.raises(ContentSchemaError, match=diagnostic):
            await get_activity(activity_id)
        response = await request(app, player, f"{ACTIVITIES}/{activity_id}")
        assert response.status_code == 500, response.text
        assert diagnostic in "\n".join(log)
    finally:
        await save(activity_id, data)


async def assert_visible(app: dict[str, str], player: str, activity_id: str, kind: str) -> None:
    listing = await request(app, player, f"{ACTIVITIES}?status=in_progress")
    assert listing.status_code == 200, listing.text
    row = next(row for row in listing.json()["activities"] if row["id"] == activity_id)
    assert (row["activity_type"], row["status"]) == (kind, "in_progress")
    detail = await request(app, player, f"{ACTIVITIES}/{activity_id}")
    assert detail.status_code == 200, detail.text
    assert detail.json() == row
    feed = await request(app, player, CATCHUP)
    assert feed.status_code == 200, feed.text
    item = next(item for item in feed.json()["items"] if item["id"] == activity_id)
    assert item["activityType"] == kind
    if kind == "purification":
        assert (item["title"], item["summary"]) == ("Purification", "Purification")
    assert activity_id not in {row["id"] for row in await get_due_activities()}


async def assert_npc_prompt(npc_id: str, prompt: str, voices: list[str], *, crafting: bool = False) -> None:
    npc = await get_npc(npc_id)
    assert npc is not None
    assert npc["name"] in prompt
    assert ", ".join(npc["personality"]) in prompt
    assert npc["speech_style"] in prompt
    if crafting:
        assert npc["role"] in prompt
    assert voices == [npc["voice_id"]]


@asynccontextmanager
async def without_seeded_npc(npc_id: str) -> AsyncIterator[None]:
    pool = await db.get_pool()
    assert await get_npc(npc_id) is not None
    removed = await pool.fetchrow("DELETE FROM npcs WHERE id=$1 RETURNING *", npc_id)
    assert removed is not None
    try:
        yield
    finally:
        await pool.execute(
            "INSERT INTO npcs (id, data, created_at, updated_at) VALUES ($1, $2, $3, $4)",
            removed["id"],
            removed["data"],
            removed["created_at"],
            removed["updated_at"],
        )
