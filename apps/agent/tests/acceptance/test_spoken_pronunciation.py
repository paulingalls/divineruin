# proof-family: catalog-seeding
"""Pack pronunciations at the live session and worker synthesis boundaries."""

import json
import logging
from collections.abc import Callable, Mapping, Sequence
from contextlib import AbstractContextManager
from functools import partial
from itertools import accumulate
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from acceptance._seed_snapshot import seed_content
from acceptance.first_episode_harness import episode, until
from acceptance.recording_synthesis import prepare_cold_player, recording_synthesis
from acceptance.release_snapshot_fixtures import apply
from acceptance.release_snapshot_fixtures import authored_release as authored_release
from acceptance.seeds import seed_player
from acceptance.test_artificer_slot_e2e import CRAFT, _begin, _craft_setup
from db_reset import reset_db_globals
from pack_files import scratch_pack
from tts_http_capture import inworld_requests as inworld_requests

import async_worker
import companion_idle
import db
import db_mutations
import event_types as E
import god_whisper_generator
import prompt_world
import world_news
from db_activity_queries import get_activity
from dialogue_parser import Segment
from exploration_agent import ExplorationAgent
from voices import DEFAULT_VOICE, VOICES
from worker_content import WorkerContent

LINE = "Brindle calls Neri to Closewood with Rook."
SYNTHESIS = "/brɪn/ calls /nɛr/ to /kləʊs/ with Rook."


def write_readings(pack: Path, neri: str = "nɛr") -> None:
    path = pack / "prompt_world.json"
    row = json.loads(path.read_text())
    readings = {"Brindle": "brɪn", "Neri": neri, "Closewood": "kləʊs", "Deepstone": "diːp"}
    for entry in row["names"]:
        if entry["name"] in readings:
            entry["ipa"] = readings[entry["name"]]
    if not any(entry["name"] == "Deepstone Guardian" for entry in row["names"]):
        row["names"].append({"name": "Deepstone Guardian", "say": "deep stone guardian", "hint": False})
    path.write_text(json.dumps(row))


async def test_live_requests_and_plain_transcripts(
    livekit_server: dict[str, str], fresh_migrated_db: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pack = scratch_pack(tmp_path, monkeypatch)
    write_readings(pack)
    monkeypatch.setenv("INWORLD_API_KEY", "test-key")
    monkeypatch.setenv("DATABASE_URL", fresh_migrated_db)
    await reset_db_globals()
    _, spoken, fragments, make_tts, observe_tts_input = recording_synthesis()
    try:
        await seed_content.main()
        with (
            prompt_world.cleared_prompt_world(),
            patch.dict(VOICES, clear=True),
            patch.object(ExplorationAgent, "tts_node", observe_tts_input),
        ):
            async with episode(
                livekit_server,
                tmp_path,
                prepare=partial(prepare_cold_player, location="fixture_quay", companion="fixture_rook"),
                initial_agent="ExplorationAgent",
                tts_factory=make_tts,
                fragment_narration=True,
            ) as run:
                await until(lambda: run.session.current_speech is None)
                cases = (
                    (LINE, LINE, [SYNTHESIS], "dm", None, "DM"),
                    (
                        f'[FIXTURE_KITE, neutral]: "{LINE}"',
                        LINE,
                        [SYNTHESIS],
                        "npc",
                        "FIXTURE_KITE",
                        "[FIXTURE_KITE, neutral]",
                    ),
                    (
                        """[FIXTURE_KITE, angry]: "Neri's Neri’s neri XNeri Neris — [call Neri] Neri." """,
                        "Neri's Neri’s neri XNeri Neris — [call Neri] Neri.",
                        ["[angry] /nɛr/'s /nɛr/’s neri XNeri Neris", "[angry] [call Neri] /nɛr/."],
                        "npc",
                        "FIXTURE_KITE",
                        "[FIXTURE_KITE, angry]",
                    ),
                    (
                        "Deepstone and Deepstone Guardian.",
                        "Deepstone and Deepstone Guardian.",
                        ["/diːp/ and Deepstone Guardian."],
                        "dm",
                        None,
                        "DM",
                    ),
                )
                for model_text, plain, expected, speaker, character, label in cases:
                    spoken.clear()
                    fragments.clear()
                    start = len(run.packets(E.TRANSCRIPT_ENTRY))
                    run.model.render = lambda _, value=model_text: value
                    await run.session.generate_reply(allow_interruptions=False).wait_for_playout()
                    await until(lambda start=start: len(run.packets(E.TRANSCRIPT_ENTRY)) > start)
                    (packet,) = run.packets(E.TRANSCRIPT_ENTRY)[start:]
                    assert (packet["text"], packet["speaker"], packet["character"]) == (plain, speaker, character)
                    path = run.session.userdata.transcript_path
                    assert path is not None
                    assert Path(path).read_text().splitlines()[-1].endswith(f"{label}: {plain}")
                    assert "".join(fragments) == model_text
                    history = run.session.history.messages()
                    assert any(
                        message.role == "assistant" and message.text_content == model_text for message in history
                    )
                    if plain == LINE:
                        assert model_text.index("Neri") + 2 in accumulate(map(len, fragments))
                    assert spoken == expected
    finally:
        await db.close_all()


async def test_worker_requests_and_plain_storage(
    authored_release: Path,
    fresh_migrated_db: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    inworld_requests: list[tuple[dict, str]],
    rolls: Callable[[Mapping[int, int | Sequence[int]]], AbstractContextManager[None]],
) -> None:
    write_readings(authored_release)
    first_release = await apply(fresh_migrated_db)
    for module in (async_worker, companion_idle, god_whisper_generator, world_news):
        monkeypatch.setattr(module, "AUDIO_DIR", str(tmp_path))
    for module in (async_worker, god_whisper_generator):
        monkeypatch.setattr(module, "send_push_notification", AsyncMock())
    monkeypatch.setattr(async_worker, "generate_notification_hook", AsyncMock(return_value=LINE))
    monkeypatch.setattr(
        async_worker,
        "generate_activity_narration",
        AsyncMock(return_value=([Segment(DEFAULT_VOICE, "neutral", LINE)], LINE, LINE)),
    )
    caplog.set_level(logging.DEBUG, logger="divineruin.tts_prerender")
    with prompt_world.cleared_prompt_world(), patch.dict(VOICES, clear=True):
        worker = await WorkerContent.start(strict=False)
        try:
            assert worker.active.release_id == first_release
            pool = await db.get_pool()
            await seed_player(pool, player_id="system", location_id="fixture_quay")
            player = "pronunciation_crafter"
            await _craft_setup(pool, player, "artificer", location_id="fixture_quay")
            receipt = await _begin(player, "crafting", CRAFT, location_id="fixture_quay")
            activity_id = receipt["activity_id"]
            await db_mutations.update_activity(activity_id, {"resolve_at": "2000-01-01T00:00:00Z"})
            with rolls({20: 14}):
                assert await async_worker.resolve_due_activities() == 1
            activity = await get_activity(activity_id)
            assert activity is not None and activity["status"] == "resolved"
            assert activity["narration_text"] == activity["narration_segments"][0]["text"] == LINE

            await pool.execute(
                "INSERT INTO world_events_log (event_id, data) VALUES ($1, $2)",
                "pronunciation_event",
                json.dumps({"description": LINE}),
            )
            with patch.object(god_whisper_generator.client.messages, "create", response_text(LINE)):
                whisper_id = await god_whisper_generator.generate_god_whisper(player, "kaelen")
            assert (
                await pool.fetchval("SELECT data->>'narration_text' FROM god_whispers WHERE id=$1", whisper_id) == LINE
            )

            with patch.object(companion_idle._client.messages, "create", response_text(f"{LINE}\n{LINE}")):
                clips = await companion_idle.generate_idle_pool("fixture_rook", count=2)
            for clip in clips:
                assert clip["audio_url"]
                stored = await get_activity(clip["id"])
                assert stored is not None and stored["text"] == LINE

            with patch.object(world_news._client.messages, "create", response_text(LINE)):
                news = await world_news.generate_world_news(player)
                assert news is not None and news["audio_url"]
                stored_news = json.loads(
                    await pool.fetchval("SELECT data FROM world_news_items WHERE id=$1", news["id"])
                )
                assert stored_news["narration_text"] == stored_news["summary"] == LINE

                write_readings(authored_release, "nɪr")
                next_release = await apply(fresh_migrated_db)
                assert next_release != first_release
                assert await worker.refresh() and worker.active.release_id == next_release
                await world_news.generate_world_news(player)

            assert [body["text"] for body, _ in inworld_requests] == [
                SYNTHESIS,
                SYNTHESIS,
                SYNTHESIS,
                SYNTHESIS,
                SYNTHESIS,
                "/brɪn/ calls /nɪr/ to /kləʊs/ with Rook.",
            ]
            request_logs = [message for message in caplog.messages if message.startswith("Inworld TTS request:")]
            assert len(request_logs) == len(inworld_requests)
            assert all("/brɪn/" not in message for message in request_logs)
        finally:
            db.use_content_handle(None)
            await worker.active.close()
            await reset_db_globals()


def response_text(text: str) -> AsyncMock:
    return AsyncMock(
        return_value=SimpleNamespace(
            content=[SimpleNamespace(type="text", text=text)],
            usage=SimpleNamespace(input_tokens=0, output_tokens=0),
        )
    )
