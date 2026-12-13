"""Exercise errand admission across surfaces and narration through the worker."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Any
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import asyncpg
import httpx
import pytest
from _zhael_fate_fixtures import game_tools
from acceptance._server import mint_server_jwt, start_server
from acceptance.seeds import seed_player
from anthropic.types import Message, ToolUseBlock, Usage
from livekit.agents import ToolError
from sample_fixtures import make_context

import db
from async_worker import _resolve_single_activity
from companion_profiles import load_companion_profiles
from companion_refusal import assigned_companion_id
from db_activity_queries import get_activity
from db_mutations import set_player_flag
from dispatch_agent import DispatchAgent

RUINS = "fixture_cave"
MISSING = "missing_errand_location"
DURATION = (37, 43)
ERRAND = "companion_errand"


@pytest.fixture(scope="module")
def errand_server(migrated_db: str) -> Iterator[dict[str, str]]:
    async def prepare() -> list[asyncpg.Record]:
        conn = await asyncpg.connect(migrated_db)
        try:
            async with conn.transaction():
                rows = await conn.fetch(
                    "SELECT id, data FROM errand_templates WHERE id = ANY($1::text[])",
                    ["relationship", "social", "scout"],
                )
                for row in rows:
                    data = json.loads(row["data"])
                    if row["id"] != "scout":
                        data["valid_destinations"].append(RUINS)
                    if row["id"] == "relationship":
                        data["valid_destinations"].append(MISSING)
                    data["duration_min_seconds"], data["duration_max_seconds"] = DURATION
                    await conn.execute(
                        "UPDATE errand_templates SET data = $2 WHERE id = $1", row["id"], json.dumps(data)
                    )
                return rows
        finally:
            await conn.close()

    async def restore(rows: list[asyncpg.Record]) -> None:
        conn = await asyncpg.connect(migrated_db)
        try:
            await conn.executemany("UPDATE errand_templates SET data = $2 WHERE id = $1", rows)
        finally:
            await conn.close()

    rows = asyncio.run(prepare())
    try:
        yield from start_server(migrated_db)
    finally:
        asyncio.run(restore(rows))


@pytest.fixture
def content_cache_namespace(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CONTENT_CACHE_PREFIX", f"errand_dispatch:{uuid4().hex}:")


@asynccontextmanager
async def _catalog_edit(pool: asyncpg.Pool, operation: tuple[str, str, str, str | None] | None) -> AsyncIterator[None]:
    if operation is None:
        yield
        return
    table, row_id, field, value = operation
    original = await pool.fetchval(f"SELECT data FROM {table} WHERE id = $1", row_id)
    data = json.loads(original)
    if value is None:
        data.pop(field, None)
    else:
        data[field] = json.loads(value)
    await pool.execute(f"UPDATE {table} SET data = $2 WHERE id = $1", row_id, json.dumps(data))
    try:
        yield
    finally:
        await pool.execute(f"UPDATE {table} SET data = $2 WHERE id = $1", row_id, original)


def _danger(value: str | None) -> tuple[str, str, str, str | None]:
    return "locations", RUINS, "danger_level", value


def _blocked(value: str | None) -> tuple[str, str, str, str | None]:
    return "errand_templates", "relationship", "blocked_danger_levels", value


async def _player(pool: asyncpg.Pool, player_id: str, class_: str, kind: str, destination: str) -> dict[str, str]:
    await seed_player(pool, player_id=player_id, class_=class_, location_id="fixture_training_yard")
    await set_player_flag(player_id, "companion_met", True, conn=pool)
    await load_companion_profiles()
    companion_id = assigned_companion_id({"class": class_})
    assert companion_id is not None
    return {"companion_id": companion_id, "errand_type": kind, "destination": destination}


async def _http(server: dict[str, str], player_id: str, params: dict[str, str]) -> httpx.Response:
    async with httpx.AsyncClient(base_url=server["base_url"], timeout=10) as client:
        return await client.post(
            "/api/activities",
            headers={"Authorization": f"Bearer {mint_server_jwt(player_id=player_id)}"},
            json={"type": ERRAND, "parameters": params},
        )


async def _voice(player_id: str, params: dict[str, str]) -> dict[str, Any]:
    session = make_context(player_id, location_id="fixture_training_yard").userdata
    call = game_tools(session, agent=DispatchAgent())
    with session._bind_authenticated_actor(player_id, 1, lambda *_: None):
        return await call("begin_activity", activity={"kind": ERRAND, **params})


async def _rows(pool: asyncpg.Pool, player_id: str) -> list[asyncpg.Record]:
    return await pool.fetch("SELECT id, data FROM async_activities WHERE player_id = $1 ORDER BY id", player_id)


@pytest.mark.parametrize(
    "case, kind, destination, class_, edit, reason",
    [
        ("unknown_type", "unknown.errand", "fixture_outer_quay", "mage", None, "Unknown errand type"),
        ("unlisted", "relationship", "fixture_smithy", "mage", None, "Invalid destination for errand type"),
        (
            "blocked_companion",
            "social",
            "fixture_inn",
            "beastcaller",
            None,
            "Companion fixture_kite cannot perform social errands",
        ),
        ("relationship_2", "relationship", RUINS, "mage", None, "relationship errands not available at danger level 2"),
        (
            "relationship_3",
            "relationship",
            RUINS,
            "mage",
            _danger("3.0"),
            "relationship errands not available at danger level 3",
        ),
        ("social_3", "social", RUINS, "mage", _danger("3"), "social errands not available at danger level 3"),
        ("missing_location", "relationship", MISSING, "mage", None, "Invalid destination for errand type"),
        *[
            (case, "relationship", RUINS, "mage", _danger(value), f"Invalid danger_level for location {RUINS}")
            for case, value in (("danger_string", '"2"'), ("danger_range", "4"), ("danger_null", "null"))
        ],
        *[
            (
                case,
                "relationship",
                RUINS,
                "mage",
                _blocked(value),
                "Invalid blocked_danger_levels for errand type relationship",
            )
            for case, value in (("blocked_missing", None), ("blocked_member", '[3,"2"]'))
        ],
    ],
    ids=lambda value: value if isinstance(value, str) else None,
)
async def test_both_surfaces_refuse_without_creating_an_activity(
    errand_server: dict[str, str],
    reset_db_pool: str,
    content_cache_namespace: None,
    case: str,
    kind: str,
    destination: str,
    class_: str,
    edit: tuple[str, str, str, str | None] | None,
    reason: str,
) -> None:
    pool = await db.get_pool()
    player_id = f"player_errand_{case}"
    params = await _player(pool, player_id, class_, kind, destination)
    async with _catalog_edit(pool, edit):
        before = await _rows(pool, player_id)
        response = await _http(errand_server, player_id, params)
        assert await _rows(pool, player_id) == before
        with pytest.raises(ToolError) as error:
            await _voice(player_id, params)
        assert await _rows(pool, player_id) == before
        assert response.status_code == 400, response.text
        assert str(error.value) == response.json()["error"] == reason


@pytest.mark.parametrize(
    "kind, edit",
    [("social", None), ("scout", _danger("3")), ("relationship", _danger(None))],
    ids=["social_at_2", "scout_at_3", "absent_danger"],
)
async def test_both_surfaces_admit_with_template_duration(
    errand_server: dict[str, str],
    reset_db_pool: str,
    content_cache_namespace: None,
    kind: str,
    edit: tuple[str, str, str, str | None] | None,
) -> None:
    pool = await db.get_pool()
    async with _catalog_edit(pool, edit):
        for surface in ("http", "voice"):
            player_id = f"player_errand_{kind}_{surface}"
            params = await _player(pool, player_id, "mage", kind, RUINS)
            if surface == "http":
                response = await _http(errand_server, player_id, params)
                assert response.status_code == 200, response.text
                receipt = response.json()
            else:
                receipt = await _voice(player_id, params)
            (row,) = await _rows(pool, player_id)
            data = json.loads(row["data"])
            assert row["id"] == receipt["activity_id"]
            assert (data["status"], data["slot"], data["activity_type"]) == ("in_progress", "companion", ERRAND)
            assert data["parameters"] == {"errand_type": kind, "destination": RUINS}
            assert (data["duration_min_seconds"], data["duration_max_seconds"]) == DURATION
            seconds = (
                datetime.fromisoformat(data["resolve_at"]) - datetime.fromisoformat(data["start_time"])
            ).total_seconds()
            assert DURATION[0] <= seconds <= DURATION[1]


async def test_registered_kite_scout_uses_the_stored_frame_and_narrator_voice(
    reset_db_pool: str,
    content_cache_namespace: None,
) -> None:
    pool = await db.get_pool()
    player_id = "player_errand_kite_narration"
    frame = "A loose shutter clacks. Kite folds its wings and drops toward the sound."
    edit = ("companions", "fixture_kite", "errand_frames", json.dumps({"scout": frame}))
    response = Message(
        id="msg_kite_scout",
        model="test",
        role="assistant",
        type="message",
        stop_reason="tool_use",
        usage=Usage(input_tokens=1, output_tokens=1),
        content=[
            ToolUseBlock(
                id="tool_kite_scout",
                name="narration_result",
                type="tool_use",
                input={
                    "segments": [{"character": "DM_NARRATOR", "emotion": "neutral", "text": "Kite lands on the rail."}],
                    "summary": "Kite returns.",
                },
            )
        ],
    )

    try:
        async with _catalog_edit(pool, edit):
            params = await _player(pool, player_id, "beastcaller", "scout", RUINS)
            receipt = await _voice(player_id, params)
            activity = await get_activity(receipt["activity_id"])
            assert activity is not None
            with (
                patch("narration._client.messages.create", AsyncMock(return_value=response)) as create,
                patch("async_worker.synthesize_segments", AsyncMock()),
                patch("async_worker.generate_notification_hook", AsyncMock(return_value="Kite returns.")),
                patch("async_worker.send_push_notification", AsyncMock()),
            ):
                await _resolve_single_activity(activity)
    finally:
        await load_companion_profiles()

    create.assert_awaited_once()
    call = create.await_args
    assert call is not None
    request = call.kwargs
    prompt = request["messages"][0]["content"]
    assert f"Errand frame: {frame}" in prompt.splitlines()
    assert "Kite's return" in prompt
    assert "Kite is non-verbal" in prompt
    assert "FIXTURE_KITE" not in prompt
    character = request["tools"][0]["input_schema"]["properties"]["segments"]["items"]["properties"]["character"]
    assert character["enum"] == ["DM_NARRATOR"]
    resolved = await get_activity(receipt["activity_id"])
    assert resolved is not None
    assert resolved["status"] == "resolved"
    assert resolved["outcome"]["narrative_context"]["companion_id"] == "fixture_kite"
    assert [segment["character"] for segment in resolved["narration_segments"]] == ["DM_NARRATOR"]
