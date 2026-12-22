"""Capture world and onboarding events from a seeded room session."""

import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from unittest.mock import AsyncMock, patch

from _paid_tests import install_paid_call_guard
from aethos_clock_fixture import fixed_clock


async def capture_world() -> dict[str, Any]:
    from catalog_fixtures import install_session_catalogs, install_test_catalogs

    install_session_catalogs()
    install_test_catalogs()
    with fixed_clock():
        return await capture_at_clock()


async def capture_at_clock() -> dict[str, Any]:
    from acceptance.mawling_harness import MawlingHarness

    import db
    import db_content_queries
    import db_mutations
    import db_queries
    import db_relationship_queries
    from bg_event_handlers import handle_events
    from companion_cue_events import publish_companion_cue
    from companion_profiles import get_companion_profile
    from companion_relationship_queries import hydrate_assigned_companion_state
    from creation_portrait import generate_player_portrait
    from creation_tools import push_creation_cards, push_creation_music, set_creation_choice
    from dialogue_parser import DEFAULT_CHARACTER
    from fate_tool_boundary import wrap_tool
    from movement_tools import move_player
    from quest_tools import update_quest
    from session_data import CreationState
    from session_tools import update_npc_disposition
    from time_of_day_events import TimeOfDayEvents
    from transcript import TranscriptLogger

    walk = MawlingHarness()
    try:
        await walk.prepare(
            companion=None,
            location="fixture_quay",
            tools=[
                wrap_tool(move_player),
                update_npc_disposition,
                update_quest,
                push_creation_cards,
                set_creation_choice,
            ],
        )
        sd = walk.sd
        pid = sd.primary_player_id
        player = await db_queries.get_player(pid)
        assert player is not None
        sd.companion = await hydrate_assigned_companion_state(pid, player, conn=walk.pool)
        assert sd.companion is not None
        companion = get_companion_profile(sd.companion.id)
        await publish_companion_cue(sd, sd.companion)
        disposition = await walk.command(
            "update_npc_disposition",
            {"npc_id": "fixture_guide", "delta": 1, "reason": "Returned the tide report", "grievance": "none"},
        )
        saved_disposition = await db_relationship_queries.get_npc_disposition("fixture_guide", pid)
        assert saved_disposition == "friendly"

        quest_id = "wire_world_whisper"
        await walk.pool.execute(
            "INSERT INTO quests (id, data) VALUES ($1, $2::jsonb)",
            quest_id,
            json.dumps(
                {
                    "name": "The Tide Report",
                    "stages": [
                        {
                            "id": "report",
                            "objective": "Report to Neri",
                            "completion_conditions": {
                                "type": "npc_interaction",
                                "npc": "fixture_guide",
                                "topic": "tide",
                            },
                            "on_complete": {"world_effects": ["event:god_whisper:player_patron"]},
                        },
                    ],
                }
            ),
        )
        sd.party.primary.patron_id = "kaelen"
        await db_mutations.set_player_quest(pid, quest_id, {"stage_id": "report", "completed_stages": []})
        sd.event_bus.drain()
        await walk.command("update_quest", {"quest_id": quest_id, "new_stage_id": 1})
        speech = []
        handle_events(sd.event_bus.drain(), sd, speech)
        assert any("Then the god speaks" in entry.instructions for entry in speech)

        for destination in ("fixture_path", "fixture_cave"):
            arrival = await walk.command("move_player", {"destination_id": destination})
        destination = await db_content_queries.get_location("fixture_cave")
        player = await db_queries.get_player(pid)
        assert destination and player and player["location_id"] == "fixture_cave"
        assert arrival["location"]["id"] == player["location_id"]
        await walk.command("move_player", {"destination_id": "fixture_path"})
        player = await db_queries.get_player(pid)
        assert player is not None and player["location_id"] == "fixture_path"
        await walk.command("move_player", {"destination_id": "fixture_quay"})
        period_events = TimeOfDayEvents(sd)
        await period_events.maybe_publish([])
        with fixed_clock(21):
            await period_events.maybe_publish([])
        await walk.command("move_player", {"destination_id": "fixture_path"})
        with fixed_clock(21):
            await walk.command("move_player", {"destination_id": "fixture_quay"})

        assert sd.room is not None
        with TemporaryDirectory() as temporary:
            logger = TranscriptLogger(sd.room, sd.event_bus, str(Path(temporary) / "session.log"))
            try:
                await logger.log_player("Can you hear the bell?", player_id=pid)
                await logger.log_dm("FIXTURE_GUIDE", "quiet", "The clapper caught.")
                await logger.log_dm(DEFAULT_CHARACTER, "", "The stone hums.")
                await logger.log_tool("move_player", "fixture_cave", "Arrived at Bell Cave")
            finally:
                logger.close()

        sd.creation_state = CreationState()
        await walk.command("push_creation_cards", {"category": "race"})
        offered = await walk.command("push_creation_cards", {"category": "class"})
        chosen = offered["options"][0]["id"]
        await walk.command("set_creation_choice", {"category": "class", "value": chosen})
        assert sd.creation_state.class_choice == chosen
        await push_creation_music("exploration", sd.room, sd.event_bus)

        import httpx

        with patch.object(httpx.AsyncClient, "post", return_value=httpx.Response(200, json={"assetId": "wire_hero"})):
            await generate_player_portrait(sd, sd.creation_state)
        player = await db_queries.get_player(pid)
        assert player is not None

        publish = sd.room.local_participant.publish_data
        assert isinstance(publish, AsyncMock)
        packets = []
        for call in publish.await_args_list:
            raw = call.args[0].decode()
            assert call.kwargs["reliable"] is True and call.kwargs["topic"] == "game_events"
            recipients = call.kwargs.get("destination_identities")
            assert recipients is None or recipients == [pid], recipients
            packets.append(raw)
        return {
            "playerId": pid,
            "packets": packets,
            "location": destination,
            "classOptions": offered["options"],
            "chosenClass": chosen,
            "companion": {"name": companion.name, "voiceId": companion.voice_id},
            "portraitUrl": player["portrait_url"],
            "disposition": disposition,
            "savedDisposition": saved_disposition,
        }
    finally:
        await walk.close()
        await db.close_all()


if __name__ == "__main__":
    install_paid_call_guard()
    print(json.dumps(asyncio.run(capture_world())))
