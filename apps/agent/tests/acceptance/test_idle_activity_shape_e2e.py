# proof-family: operations
"""Idle clip admission and visibility through worker and HTTP surfaces."""

from collections.abc import AsyncIterator
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from acceptance._activity_shape_helpers import ACTIVITIES, CATCHUP, request
from acceptance._activity_shape_helpers import server as server
from acceptance.seeds import seed_player

import companion_idle
import db
from db_activity_queries import get_activity, get_due_activities, get_player_activities
from world_schema import ContentSchemaError


@pytest.fixture
async def idle_pool(reset_db_pool: str) -> AsyncIterator[None]:
    pool = await db.get_pool()
    system_existed = await pool.fetchval("SELECT EXISTS(SELECT FROM players WHERE player_id='system')")
    if not system_existed:
        await seed_player(pool, player_id="system", location_id="fixture_quay")
    response = SimpleNamespace(
        content=[SimpleNamespace(type="text", text="The fire cracks.\nThe coals settle.")],
        usage=SimpleNamespace(input_tokens=0, output_tokens=0),
    )
    try:
        with (
            patch.object(companion_idle._client.messages, "create", AsyncMock(return_value=response)),
            patch.object(companion_idle, "synthesize_to_file", AsyncMock(side_effect=ValueError("offline TTS"))),
        ):
            yield
    finally:
        if not system_existed:
            await pool.execute("DELETE FROM players WHERE player_id='system'")


@pytest.mark.parametrize("malformed", [False, True], ids=["heard", "malformed"])
async def test_idle_clip_uses_its_existing_read_surfaces(server, idle_pool: None, malformed: bool) -> None:
    app, _ = server
    companion = "fixture_rook"
    (clip,) = await companion_idle.generate_idle_pool(companion, count=1)
    activity_id = clip["id"]
    pool = await db.get_pool()
    try:
        listing = await request(app, "system", ACTIVITIES)
        assert listing.status_code == 200, listing.text
        row = next(row for row in listing.json()["activities"] if row["id"] == activity_id)
        assert row == {**clip, "type": "idle_clip"}
        assert row["audio_url"] is None
        assert activity_id not in {row["id"] for row in await get_due_activities()}
        feed = await request(app, "system", CATCHUP)
        assert feed.status_code == 200, feed.text
        assert activity_id not in {item["id"] for item in feed.json()["items"]}
        if malformed:
            await pool.execute("UPDATE async_activities SET data=data - 'text' WHERE id=$1", activity_id)
            with pytest.raises(ContentSchemaError, match=f"{activity_id}: /text"):
                await companion_idle.get_idle_clip(companion, "system")
            assert (
                await pool.fetchval("SELECT data->>'heard' FROM async_activities WHERE id=$1", activity_id) == "false"
            )
        else:
            heard = await companion_idle.get_idle_clip(companion, "system")
            assert heard is not None and heard["id"] == activity_id
            stored = await get_activity(activity_id)
            assert stored is not None and stored["heard"] is True
            assert await companion_idle.get_idle_clip(companion, "system") is None
    finally:
        await pool.execute("DELETE FROM async_activities WHERE id=$1", activity_id)


async def test_idle_batch_refuses_second_clip_before_storing_any(
    idle_pool: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen = []
    original = companion_idle.activity_data

    def remove_text(clip_id: str, data: dict) -> dict:
        seen.append(clip_id)
        if len(seen) == 2:
            del data["text"]
        return original(clip_id, data)

    monkeypatch.setattr(companion_idle, "activity_data", remove_text)
    pool = await db.get_pool()
    before = await get_player_activities("system")
    with pytest.raises(ContentSchemaError, match=r"idle_[a-f0-9]+: /text"):
        await companion_idle.generate_idle_pool("fixture_rook", count=2)
    assert len(seen) == 2
    assert await get_player_activities("system") == before
    assert await pool.fetchval("SELECT count(*) FROM async_activities WHERE id=ANY($1)", seen) == 0
