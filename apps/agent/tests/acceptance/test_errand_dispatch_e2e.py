# proof-family: npc-dispatch
"""Exercise errand admission across surfaces and narration through the worker."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from datetime import UTC, datetime
from functools import partial
from importlib import import_module
from pathlib import Path
from typing import cast
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import asyncpg
import pytest
from acceptance._server import start_server
from acceptance.errand_dispatch_harness import ERRAND, dispatch_http, dispatch_voice, errand_params, resolve_voice
from acceptance.seeds import seed_player
from anthropic.types import Message, ToolUseBlock, Usage
from livekit.agents import ToolError
from pack_files import pack_file
from sample_fixtures import FixedRng

import db
import db_queries
from async_worker import _resolve_single_activity
from companion_profiles import load_companion_profiles
from companion_refusal import assigned_companion_id
from creation_rules import build_character_data
from db_activity_queries import get_activity
from db_mutations import create_player, set_player_flag, update_activity
from db_mutations_companion import upsert_companion_relationship
from db_relationship_queries import get_companion_relationship
from errand_resolution import resolve_errand_outcome
from player_projections import stamp_player_projections

RUINS = "fixture_cave"
MISSING = "missing_errand_location"
DURATION = (37, 43)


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
    player = await db_queries.get_player(player_id, conn=pool)
    assert player is not None
    companion_id = assigned_companion_id(player)
    assert companion_id is not None
    return errand_params(companion_id, kind, destination)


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
            "beastmaster",
            None,
            "Companion fixture_kite cannot perform social errands",
        ),
        (
            "relationship_2_at_night",
            "relationship",
            RUINS,
            "mage",
            ("locations", RUINS, "conditions", '{"time_night":{"danger_level":0}}'),
            "relationship errands not available at danger level 2",
        ),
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
    set_aethos_clock,
    case: str,
    kind: str,
    destination: str,
    class_: str,
    edit: tuple[str, str, str, str | None] | None,
    reason: str,
) -> None:
    pool = await db.get_pool()
    set_aethos_clock(18)
    player_id = f"player_errand_{case}"
    params = await _player(pool, player_id, class_, kind, destination)
    async with _catalog_edit(pool, edit):
        before = await _rows(pool, player_id)
        response = await dispatch_http(errand_server, player_id, params)
        assert await _rows(pool, player_id) == before
        with pytest.raises(ToolError) as error:
            await dispatch_voice(player_id, params)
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
                response = await dispatch_http(errand_server, player_id, params)
                assert response.status_code == 200, response.text
                receipt = response.json()
            else:
                receipt = await dispatch_voice(player_id, params)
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


@pytest.fixture
async def production_database(fresh_migrated_db: str, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[str]:
    monkeypatch.setenv("DATABASE_URL", fresh_migrated_db)
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[4] / "scripts"))
    await db.close_all()
    try:
        yield fresh_migrated_db
    finally:
        await db.close_all()


async def test_registered_kite_scout_uses_the_stored_frame_and_narrator_voice(
    production_database: str,
    content_cache_namespace: None,
) -> None:
    seed = import_module("seed_content").seed
    pool = await db.get_pool()
    player_id = f"player_errand_kite_{uuid4().hex}"
    async with db.transaction() as conn:
        await seed(conn, production=True)
    player = build_character_data("Vale", "human", "mage", None, "", created_at=datetime.now(UTC))
    player["location_id"] = "fixture_training_yard"
    await create_player(player_id, None, player)
    classless_id = f"uncreated_{uuid4().hex}"
    await pool.execute("INSERT INTO players (player_id, data) VALUES ($1, '{}')", classless_id)
    await set_player_flag(player_id, "companion_met", True, conn=pool)
    async with db.transaction() as conn:
        await conn.execute("UPDATE players SET data=data-'companion' WHERE player_id=$1", player_id)
        await seed(conn, production=True)
    stamped = await db_queries.get_player(player_id)
    assert stamped is not None
    assert stamped["companion"]["assigned_id"] == "fixture_rook"
    assert await pool.fetchval("SELECT data FROM players WHERE player_id=$1", classless_id) == "{}"
    async with db.transaction() as conn:
        await conn.execute(
            """UPDATE players SET data=jsonb_set(data, '{companion,assigned_id}', '"fixture_kite"')
               WHERE player_id=$1""",
            player_id,
        )
        await seed(conn, production=True)
    stamped = await db_queries.get_player(player_id)
    assert stamped is not None
    assert stamped["companion"]["assigned_id"] == "fixture_kite"
    for companion_id, affinity in (("fixture_kite", 2), ("fixture_rook", 9)):
        await upsert_companion_relationship(
            player_id, companion_id, relationship_tier=1, session_count=1, affinity=affinity, session_memories=[]
        )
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

    async with _catalog_edit(pool, edit):
        await load_companion_profiles()
        params = errand_params(stamped["companion"]["assigned_id"], "scout", RUINS)
        wrong_params = {**params, "companion_id": "fixture_rook"}
        wrong_owner = "fixture_rook is not this player's companion; the assigned companion is fixture_kite"
        with contextmanager(start_server)(production_database) as server:
            wrong = await dispatch_http(server, player_id, wrong_params)
            assert wrong.status_code == 400, wrong.text
            assert wrong.json()["error"] == wrong_owner
            with pytest.raises(ToolError, match=wrong_owner):
                await dispatch_voice(player_id, wrong_params)
            dispatched = await dispatch_http(server, player_id, params)
            assert dispatched.status_code == 200, dispatched.text

        activity = await get_activity(dispatched.json()["activity_id"])
        assert activity is not None
        with (
            patch("async_worker.resolve_errand_outcome", partial(resolve_errand_outcome, rng=FixedRng(20))),
            patch("narration._client.messages.create", AsyncMock(return_value=response)) as create,
            patch("async_worker.synthesize_segments", AsyncMock()),
            patch("async_worker.generate_notification_hook", AsyncMock(return_value="Kite returns.")),
            patch("async_worker.send_push_notification", AsyncMock()),
        ):
            await _resolve_single_activity(activity)

        resolved = await get_activity(activity["id"])
        assert resolved is not None
        assert resolved["status"] == "resolved"
        outcome = resolved["outcome"]
        assert outcome["narrative_context"]["companion_id"] == "fixture_kite"
        assert outcome["narrative_context"]["companion_name"] == "Kite"
        assert outcome["relationship_change"] == 1
        kite = await get_companion_relationship(player_id, "fixture_kite")
        rook = await get_companion_relationship(player_id, "fixture_rook")
        assert kite is not None and kite["affinity"] == 3
        assert rook is not None and rook["affinity"] == 9
        assert [segment["character"] for segment in resolved["narration_segments"]] == ["DM_NARRATOR"]

        dispatched = await dispatch_voice(player_id, params)
        activity_id = dispatched["activity_id"]
        await update_activity(activity_id, {"resolve_at": "2026-01-01T00:00:00+00:00"})
        await pool.execute("UPDATE players SET data=data-'companion' WHERE player_id=$1", player_id)
        with pytest.raises(
            ToolError, match=f"Cannot resolve errand {activity_id}: Player has no valid assigned companion stamp"
        ):
            await resolve_voice(player_id, activity_id)
        await pool.execute(
            "UPDATE players SET data=data || jsonb_build_object('companion', $2::jsonb) WHERE player_id=$1",
            player_id,
            json.dumps(stamped["companion"]),
        )
        receipt = await resolve_voice(player_id, activity_id)
        resolved = await get_activity(activity_id)
        assert resolved is not None and resolved["outcome"] == receipt
        assert receipt["narrative_context"]["companion_id"] == "fixture_kite"
        assert receipt["narrative_context"]["companion_name"] == "Kite"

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


async def test_creation_stamps_each_fixture_archetype(reset_db_pool: str) -> None:
    archetypes = json.loads(pack_file("archetypes.json").read_text())
    companions = json.loads(pack_file("companions.json").read_text())
    pool = await db.get_pool()
    auth_id = f"assignment_auth_{uuid4().hex}"
    await pool.execute("INSERT INTO players (player_id, data) VALUES ($1, '{}')", auth_id)
    for index, archetype in enumerate(archetypes):
        class_id = archetype["id"]
        matches = [row["id"] for row in companions if class_id in row["complements"]]
        assert len(matches) == 1, (class_id, matches)
        player_id = auth_id if index == 0 else f"assignment_{uuid4().hex}"
        data = build_character_data("Vale", "human", class_id, None, "", created_at=datetime.now(UTC))
        result = await create_player(player_id, None, data)
        stored = await db_queries.get_player(player_id)
        assert stored is not None
        assert stored["companion"]["assigned_id"] == matches[0]
        assert result["companion"] == stored["companion"]

    replacement = build_character_data("Vale", "human", "spy", None, "", created_at=datetime.now(UTC))
    replacement["companion"] = {"journal": "An unrelated detail."}
    await create_player(auth_id, None, replacement)
    stored = await db_queries.get_player(auth_id)
    assert stored is not None
    assert stored["companion"] == {"assigned_id": "fixture_kite", "journal": "An unrelated detail."}


@pytest.mark.parametrize(
    ("companion_id", "complements", "diagnostic"),
    [
        ("fixture_rook", "[]", "archetype 'mage' matches 0 companions: []"),
        ("fixture_kite", '["mage"]', "archetype 'mage' matches 2 companions: ['fixture_kite', 'fixture_rook']"),
    ],
)
async def test_invalid_complements_rollback_character_creation(
    reset_db_pool: str, companion_id: str, complements: str, diagnostic: str
) -> None:
    pool = await db.get_pool()
    player_id = f"assignment_auth_{uuid4().hex}"
    await pool.execute("INSERT INTO players (player_id, data) VALUES ($1, '{}')", player_id)
    player = build_character_data("Vale", "human", "mage", None, "", created_at=datetime.now(UTC))
    async with _catalog_edit(pool, ("companions", companion_id, "complements", complements)):
        with pytest.raises(ValueError) as caught:
            await create_player(player_id, None, player)
        assert str(caught.value) == diagnostic
    assert await pool.fetchval("SELECT data FROM players WHERE player_id=$1", player_id) == "{}"


async def test_projection_sees_uncommitted_complements_and_repairs_null(reset_db_pool: str) -> None:
    pool = await db.get_pool()
    async with pool.acquire() as conn:
        transaction = conn.transaction()
        await transaction.start()
        try:
            player_id = f"assignment_pending_{uuid4().hex}"
            await conn.execute(
                """INSERT INTO players (player_id, data)
                   VALUES ($1, '{"class":"mage","level":1,"companion":{"assigned_id":null,"journal":"Keep"}}')""",
                player_id,
            )
            await conn.execute(
                """UPDATE companions SET data=jsonb_set(data, '{complements}',
                    CASE WHEN id='fixture_kite' THEN '["mage"]'::jsonb ELSE '[]'::jsonb END)"""
            )
            projected = await stamp_player_projections(player_id, conn=cast(asyncpg.Connection, conn))
            stored = await conn.fetchval("SELECT data FROM players WHERE player_id=$1", player_id)
            assert (
                projected["companion"]
                == json.loads(stored)["companion"]
                == {"assigned_id": "fixture_kite", "journal": "Keep"}
            )
        finally:
            await transaction.rollback()
