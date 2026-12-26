# proof-family: world
"""Authored arrival cues and effects through the live session boundary."""

import json

from acceptance.first_episode_harness import episode, prepare_persisted_player, until
from acceptance.fresh_recap_harness import RecapHarness
from acceptance.play_event_rows import ledger_rows, refuse_ledger_insert
from acceptance.release_snapshot_fixtures import apply
from acceptance.release_snapshot_fixtures import authored_release as authored_release
from authored_event_fixture import authored_event, install_events
from quest_fixtures import stored_quest_progress

import db
import db_mutations
import db_quest_queries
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


async def test_session_entry_rolls_back_an_authored_quest_when_the_ledger_refuses(
    reset_db_pool, livekit_server, monkeypatch, caplog
):
    for key, value in (("URL", "ws_url"), ("API_KEY", "api_key"), ("API_SECRET", "api_secret")):
        monkeypatch.setenv(f"LIVEKIT_{key}", livekit_server[value])
    event = authored_event(
        "fixture_cave", "The beacon demands a watch.", world_effects=["start_quest:fixture_beacon_watch"]
    )
    await db.pin_content_release()
    async with RecapHarness(livekit_server, location="fixture_cave") as harness, install_events(event):
        pool = await db.get_pool()
        player = await harness.player()
        async with refuse_ledger_insert(pool, player, "quest") as diagnostic:
            job = await harness.start(player)
            await job.wait()
            await until(
                lambda: any(diagnostic in str(record.exc_info[1]) for record in caplog.records if record.exc_info)
            )
        assert await db_quest_queries.get_player_quest(player, "fixture_beacon_watch") is None
        assert not await pool.fetchval("SELECT 1 FROM event_occurrences WHERE event_id=$1", event["id"])
        assert not await ledger_rows(pool, player, "quest")

        retry = await harness.player()
        new_job = await harness.start(retry)
        sd = await new_job.wait()
        await until(lambda: sd.background is not None and sd.background._task is not None)
        assert await ledger_rows(await db.get_pool(), retry, "quest") == [
            (sd.session_id, {"quest_id": "fixture_beacon_watch", "old_stage": None, "new_stage": "fixture_take_watch"})
        ]
