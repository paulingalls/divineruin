# proof-family: world
"""Greyvale's authored arrival through the registered movement and quest tools."""

import asyncio
import json
from unittest.mock import AsyncMock, patch

import pytest
from acceptance._gate_party import connect_gate_party
from acceptance.combat_harness_helpers import mock_combat_agent_factory as mock_combat_agent_factory
from acceptance.emris_reveal_walk import set_patron, setup
from acceptance.greyvale_arc_walk_harness import QUEST, TOWN
from acceptance.quest_decision_walk import command, decision_walk
from acceptance.ruins_fight_walk import RuinsFightWalk
from acceptance.seeds import seed_player
from quest_fixtures import stored_quest_progress

import db_activity_queries
import db_mutations
import db_quest_queries
import event_rows
import event_types as E

pytestmark = pytest.mark.pack_acceptance
NORTH = "greyvale_wilderness_north"
PATROL = "hollow_patrol_encounter"


@pytest.mark.parametrize("route", ["arrival", "companion", "stage_start", "later"])
def test_patrol_cue(harness, route, rolls):
    async def check():
        arc = await RuinsFightWalk().start(harness, "end_combat")
        await arc.reward_road()
        if route != "companion":
            arc.sd.companion = None
        row = json.loads(await arc.pool.fetchval("SELECT data FROM events WHERE id=$1", PATROL))
        arc.sd.event_bus.drain()

        if route in {"arrival", "companion"}:
            update = await arc.command("update_quest", {"quest_id": QUEST, "new_stage_id": 2})
            assert "authored_events" not in update
        elif route == "later":
            await db_mutations.set_player_quest(arc.player, QUEST, await stored_quest_progress(QUEST, 3, conn=arc.pool))

        if route == "companion":
            arc.tool = "travel"
            with rolls({20: 20}):
                arrival = await arc.arrive(NORTH)
            arc.tool = "move_player"
        else:
            arrival = await arc.arrive(NORTH)
        events = arc.sd.event_bus.drain()
        assert any(e.event_type == E.LOCATION_CHANGED for e in events)
        await arc.bg._process_events(events, timed_out=False)
        lines = [s.instructions for s in arc.bg._speech_queue]
        if route in {"stage_start", "later"}:
            assert "authored_events" not in arrival
            assert any("just arrived" in line for line in lines)
            if route == "later":
                return
            arrival = await arc.command("update_quest", {"quest_id": QUEST, "new_stage_id": 2})
        (cue,) = arrival["authored_events"]["cues"]
        assert arrival["authored_events"]["instruction"] == "Speak these cues once to the party."
        assert cue["description"] == row["description"]
        assert cue["key_beats"] == row["dm_instructions"]["key_beats"]
        assert any("two" in beat.lower() and "shade" in beat.lower() for beat in cue["key_beats"])
        if route in {"arrival", "companion"}:
            assert not any("just arrived" in line or "the wrongness" in line for line in lines)
        assert arc.sd.combat_state is None
        assert (
            await arc.pool.fetchval(
                "SELECT event_id FROM event_occurrences WHERE player_id=$1 AND event_id=$2", arc.player, PATROL
            )
            == PATROL
        )

        if route == "arrival":
            first = await arc.surfaced("hollow_patrol_greyvale", refresh=False)
            arc.outcome = "fled"
            assert "authored_events" not in await arc.end()
            progress = await db_quest_queries.get_player_quest(arc.player, QUEST)
            assert progress and progress["stage_id"] == "stage_3_first_contact"
            await arc.bg._process_events(arc.sd.event_bus.drain(), timed_out=False)

        await arc.arrive(TOWN)
        arc.sd.event_bus.drain()
        arc.bg._speech_queue.clear()
        assert "authored_events" not in await arc.arrive(NORTH)
        await arc.bg._process_events(arc.sd.event_bus.drain(), timed_out=False)
        ordinary = [speech.instructions for speech in arc.bg._speech_queue]
        assert any("just arrived" in line for line in ordinary)
        if route == "companion":
            assert any("the wrongness" in line for line in ordinary)

        if route == "arrival":
            retry = await arc.surfaced("hollow_patrol_greyvale", refresh=False)
            assert retry.combat_id != first.combat_id
            await arc.finish_setup("end_combat")
            arc.outcome = "victory"
            victory = await arc.end()
            assert "authored_events" not in victory
            (update,) = victory["quest_updates"]
            assert update["new_stage"] == 3
            progress = await db_quest_queries.get_player_quest(arc.player, QUEST)
            assert progress and progress["stage_id"] == "stage_4_the_ruins"

    harness.run_sync(check())


def test_party_completion_keeps_the_guest_threshold_whisper(harness, monkeypatch, set_aethos_clock):
    set_aethos_clock(14)

    async def check():
        await event_rows.load_event_rows()
        location = "accord_dockside"
        arc = await setup(harness, "kaelen", location)
        guest = await seed_player(arc.pool, player_id=f"{arc.player}_guest", location_id=location)
        await db_mutations.set_player_quest(guest, QUEST, await stored_quest_progress(QUEST, 7, conn=arc.pool))
        for pid, name, patron in ((arc.player, "Rowan", "kaelen"), (guest, "Mara", "syrath")):
            await arc.pool.execute(
                "UPDATE players SET data=data || $2::jsonb WHERE player_id=$1",
                pid,
                json.dumps(
                    {
                        "name": name,
                        "divine_favor": {"patron": patron, "level": 20, "max": 100, "last_whisper_level": 0},
                    }
                ),
            )
        await connect_gate_party(arc.sd, arc.player, guest, monkeypatch)
        arc.sd.event_bus.drain()
        arc.bg._speech_queue.clear()

        receipt = await command(arc, 8)
        assert not receipt.is_error, receipt.output
        events = arc.sd.event_bus.drain()
        favor = [e for e in events if e.event_type == E.DIVINE_FAVOR_CHANGED]
        assert {e.payload["player_id"]: e.payload["amount"] for e in favor} == {arc.player: 5, guest: 5}
        [whisper] = [e for e in events if e.event_type == E.WORLD_EVENT]
        row = json.loads(await arc.pool.fetchval("SELECT data FROM events WHERE id='god_whisper_patron'"))
        mood = row["dm_instructions"]["mood"]
        with (
            patch("background_process.deliver_speech", new_callable=AsyncMock, return_value=True) as speak,
            patch("background_process.asyncio", wraps=asyncio) as timing,
        ):
            timing.sleep = AsyncMock()
            await arc.bg._process_events(favor, timed_out=False)
            [threshold] = arc.bg._speech_queue
            assert threshold.recipient_id == guest and mood not in threshold.instructions
            await arc.bg._deliver_speech()
            await arc.bg._process_events([whisper], timed_out=False)
            [recognition] = arc.bg._speech_queue
            assert recognition.recipient_id == arc.player and mood in recognition.instructions
            await arc.bg._deliver_speech()
        guest_line, primary_line = [call.args[1] for call in speak.await_args_list]
        assert 'for "Mara"' in guest_line and mood not in guest_line
        assert 'for "Rowan"' in primary_line and mood in primary_line
        for pid in (arc.player, guest):
            favor_row = await db_activity_queries.get_divine_favor(pid)
            assert favor_row and favor_row["level"] == favor_row["last_whisper_level"] == 25

    harness.run_sync(check())


@pytest.mark.parametrize("same_quest", [False, True])
def test_completed_progress_does_not_replay_recognition(harness, monkeypatch, set_aethos_clock, same_quest):
    set_aethos_clock(14)

    async def check():
        await event_rows.load_event_rows()
        if same_quest:
            arc = await decision_walk(harness)
            await set_patron(arc, "kaelen")
            guest = await seed_player(arc.pool, player_id=f"{arc.player}_guest", location_id=arc.sd.location_id)
            await db_mutations.set_player_quest(
                guest, QUEST, await stored_quest_progress(QUEST, 7, conn=arc.pool, status="completed")
            )
            await connect_gate_party(arc.sd, arc.player, guest, monkeypatch)
            advance = command(arc, 7, "show_companion")
        else:
            arc = await decision_walk(harness, "defend_millhaven", 1)
            await db_mutations.set_player_quest(
                arc.player, QUEST, await stored_quest_progress(QUEST, 7, conn=arc.pool, status="completed")
            )
            await set_patron(arc, "kaelen")
            advance = command(arc, 2, "evacuation_supplies")
        arc.sd.event_bus.drain()
        receipt = await advance
        assert not receipt.is_error, receipt.output
        assert all(event.event_type != E.WORLD_EVENT for event in arc.sd.event_bus.drain())
        assert not await arc.pool.fetchval(
            "SELECT event_id FROM event_occurrences WHERE event_id='god_whisper_patron' AND player_id=$1",
            arc.player,
        )

    harness.run_sync(check())
