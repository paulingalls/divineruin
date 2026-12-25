"""Capture production recaps from PostgreSQL, HTTP and room data."""

import asyncio
import json
import os
import time
from contextlib import contextmanager
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
from _paid_tests import install_paid_call_guard

install_paid_call_guard()

from acceptance._server import mint_server_jwt, start_server  # noqa: E402
from acceptance.seeds import seed_player  # noqa: E402
from catalog_fixtures import install_session_catalogs  # noqa: E402
from pack_files import town_location  # noqa: E402
from sample_fixtures import make_mock_room  # noqa: E402

import db  # noqa: E402
from db_mutations_divine import save_story_moment  # noqa: E402
from db_quest_queries import get_last_session_summary  # noqa: E402
from session_data import SessionData  # noqa: E402
from session_end import run_session_end  # noqa: E402
from session_outcome import startup  # noqa: E402
from session_versions import SessionVersions  # noqa: E402

NARRATIVE = {
    "summary": "You followed the bells to a hidden door.",
    "key_events": ["Found the hidden door"],
    "decisions": ["Kept the door shut"],
    "next_hooks": ["Find who rang the bells"],
}
RECENT_EVENTS = ["Bells rang.", "A door creaked."]
METRICS = {
    "xp_earned": 17,
    "items_found": ["Brass key", "Wax seal"],
    "quest_progress": ["Found the archive"],
    "locations_visited": ["Bell tower"],
}
MOMENTS = [
    {"moment_key": "bell", "description": "The bell shook the rafters.", "image_url": "/api/assets/images/bell"},
    {"moment_key": "door", "description": "Cold air slipped under the door.", "image_url": None},
]


async def capture(client: httpx.AsyncClient, narrative: dict | None) -> dict:
    owner = f"wire-session-summary-{uuid4()}"
    location = town_location()
    pool = await db.get_pool()
    redis = await db.get_redis()
    room = make_mock_room()
    try:
        await seed_player(pool, player_id=owner, class_="warrior", location_id=location)
        async with startup(owner, "wire-session-summary", SessionVersions()) as (session_id, predecessor):
            assert session_id and predecessor is not None
            sd = SessionData(player_id=owner, location_id=location, session_id=session_id, room=room)
            sd.session_start_time = time.time() - 3600
            for event in RECENT_EVENTS:
                sd.record_event(event)
            sd.record_player_metric(owner, "xp_earned", 17)
            sd.record_item_found(owner, "Brass key")
            sd.record_item_found(owner, "Wax seal")
            sd.record_player_metric(owner, "quest_progress", "Found the archive")
            sd.record_player_metric(owner, "locations_visited", "Bell tower")
            await save_story_moment(session_id, owner, "bell", "The bell shook the rafters.", "bell", "bell")
            await save_story_moment(session_id, owner, "door", "Cold air slipped under the door.", "door", None)
            with patch("session_summary._call_llm_summary", AsyncMock(return_value=narrative)):
                await run_session_end(sd)
            assert predecessor.lifetime is not None
            await predecessor.lifetime.close("player_leave")

        room.local_participant.publish_data.assert_awaited_once()
        packet = room.local_participant.publish_data.await_args.args[0].decode()
        saved = await get_last_session_summary(owner)
        response = await client.get("/api/session/recap", headers={"Authorization": f"Bearer {mint_server_jwt(owner)}"})
        assert response.status_code == 200, response.text
        recap = response.json()
        assert saved is not None
        assert saved["duration"] >= 3600
        expected_narrative = (
            NARRATIVE
            if narrative == NARRATIVE
            else {"summary": " ".join(RECENT_EVENTS), "key_events": RECENT_EVENTS, "decisions": [], "next_hooks": []}
        )
        expected = {
            **expected_narrative,
            **METRICS,
            "duration": saved["duration"],
            "story_moments": MOMENTS,
        }
        assert saved == {**expected, "session_id": session_id}, saved
        assert recap == saved, recap
        assert json.loads(packet) == {"type": "session_end", **expected}, packet
        return {"owner": owner, "recap": recap, "packet": packet}
    finally:
        try:
            await redis.delete(f"session_outcome:{owner}")
        finally:
            await pool.execute("DELETE FROM players WHERE player_id=$1", owner)


async def main() -> None:
    install_session_catalogs()
    try:
        with contextmanager(start_server)(os.environ["DATABASE_URL"]) as server:
            async with httpx.AsyncClient(base_url=server["base_url"]) as client:
                incomplete = {key: value for key, value in NARRATIVE.items() if key != "next_hooks"}
                captures = {
                    name: await capture(client, narrative)
                    for name, narrative in (
                        ("LLM", NARRATIVE),
                        ("unavailable LLM", None),
                        ("missing next_hooks", incomplete),
                    )
                }
        print(json.dumps(captures))
    finally:
        await db.close_all()


if __name__ == "__main__":
    asyncio.run(main())
