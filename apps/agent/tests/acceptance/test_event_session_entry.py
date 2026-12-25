# proof-family: world
"""Authored arrival cues and effects through the live session boundary."""

import json

from acceptance.first_episode_harness import episode, prepare_persisted_player, until
from acceptance.release_snapshot_fixtures import apply
from acceptance.release_snapshot_fixtures import authored_release as authored_release
from authored_event_fixture import authored_event
from quest_fixtures import stored_quest_progress

import db_mutations
import event_types as E
from background_process import BackgroundProcess
from bg_speech import SpeechPriority


async def test_session_entry_speaks_once_across_reconnect_and_a_new_session(
    fresh_migrated_db, authored_release, livekit_server, tmp_path, monkeypatch
):
    cue = "The bell rings once."
    second_cue = "Water patters into the hollow stone."
    competing_cue = "A shout cuts across the chamber."
    item_id = "chain_shirt"
    path = authored_release / "events.json"
    rows = json.loads(path.read_text())
    rows.append(
        authored_event(
            "fixture_cave",
            second_cue,
            world_effects=[f"grant_item:{item_id}", "fixture_tidemenders_circle_reputation completed_faction_quest"],
        )
    )
    path.write_text(json.dumps(rows))
    await apply(fresh_migrated_db)
    queue = BackgroundProcess._queue_speech

    def compete(background, priority, instructions, **kwargs):
        queue(background, priority, instructions, **kwargs)
        if cue in instructions:
            queue(background, SpeechPriority.CRITICAL, competing_cue)

    monkeypatch.setattr(BackgroundProcess, "_queue_speech", compete)

    async def prepare(player_id: str) -> None:
        await prepare_persisted_player(player_id, location="fixture_cave", companion="fixture_rook")
        await db_mutations.set_player_quest(player_id, "fixture_bell", await stored_quest_progress("fixture_bell", 1))

    first = tmp_path / "entry"
    first.mkdir()
    async with episode(livekit_server, first, prepare=prepare, preserve=True, initial_agent="ExplorationAgent") as run:
        await until(lambda: run.instructed(cue) and run.instructed(competing_cue))
        assert run.instructed(second_cue)
        assert [text for _, text in run.speeches if second_cue in text and cue in text]
        assert sum(cue in instructions for _, instructions in run.speeches) == 1
        await until(lambda: bool(run.packets(E.ITEM_ACQUIRED)))
        assert [packet["item_id"] for packet in run.packets(E.ITEM_ACQUIRED)] == [item_id]
        assert any("fixture_tidemenders_circle reputation +5" in note for note in run.session.userdata.recent_events)
        await run.reconnect()
        await until(lambda: run.instructed("The player reconnected after a brief drop."))
        assert sum(cue in instructions for _, instructions in run.speeches) == 1
        assert not run.instructed("quest_stage_exact")
        player = run.player_id
    second = tmp_path / "reentry"
    second.mkdir()
    async with episode(livekit_server, second, player_id=player, initial_agent="ExplorationAgent") as run:
        await until(lambda: bool(run.packets(E.SESSION_INIT)))
        assert all(cue not in instructions for _, instructions in run.speeches)
        assert not run.packets(E.ITEM_ACQUIRED)
