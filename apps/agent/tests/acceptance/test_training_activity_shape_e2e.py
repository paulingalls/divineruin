"""Training row admission through the existing voice, worker and HTTP surfaces."""

import json
from collections import deque
from collections.abc import AsyncIterator, Iterator
from dataclasses import asdict
from datetime import datetime
from unittest.mock import AsyncMock

import pytest
from _training_cycle_fixtures import DUE, choose_training, reach_midpoint, start_program, training_location
from _zhael_fate_fixtures import game_tools
from acceptance._activity_shape_helpers import assert_npc_prompt
from acceptance._server import start_server
from acceptance._training_shape_helpers import SAVE, assert_bad_types, assert_refused, assert_required
from acceptance.seeds import seed_player
from acceptance.test_training_catalog_cycle import VARIANT, authenticated_client, prepare_voice, voice_start
from sample_fixtures import make_context

import async_worker_training as worker
import db
import db_queries
import db_training
from activity_templates import build_narration_prompt
from db_content_queries import get_training_program
from dialogue_parser import Segment
from dispatch_agent import DispatchAgent
from speaker_context import build_speaker_context
from training_rules import TrainingState, load_training_activity_types
from warm_prompts import format_training_section
from world_schema import ContentSchemaError

READ = "SELECT * FROM training_activities WHERE id = $1"
PLAYER = "player_training_shape"
OTHER_PLAYER = "player_training_shape_other"


@pytest.fixture(scope="module")
def server(migrated_db: str) -> Iterator[tuple[dict[str, str], deque[str]]]:
    log: deque[str] = deque(maxlen=200)
    for app in start_server(migrated_db, log_tail=log):
        yield app, log


@pytest.fixture
def push(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    push = AsyncMock()
    monkeypatch.setattr(worker, "send_push_notification", push)
    return push


@pytest.fixture(autouse=True)
async def isolate_player(reset_db_pool: str) -> AsyncIterator[None]:
    pool = await db.get_pool()
    try:
        yield
    finally:
        await pool.execute("DELETE FROM players WHERE player_id = ANY($1::text[])", [PLAYER, OTHER_PLAYER])


@pytest.mark.parametrize("surface", ["catchup", "activity-templates", "worker", "midpoint"])
async def test_existing_readers_refuse_a_renamed_field(
    server: tuple[dict[str, str], deque[str]], reset_db_pool: str, push: AsyncMock, surface: str
) -> None:
    pool = await db.get_pool()
    await prepare_voice(pool, PLAYER, "ordinary")
    activity_id = (await voice_start(PLAYER, "ordinary"))["activity_id"]
    if surface in ("worker", "midpoint"):
        await pool.execute(DUE, activity_id)
    if surface == "midpoint":
        assert await worker.advance_training_cycles() == 1

    row = await pool.fetchrow(READ, activity_id)
    assert row is not None
    bad = json.loads(row["data"])
    bad["first_half_duration"] = bad.pop("first_half_seconds")
    await pool.execute(SAVE, activity_id, json.dumps(bad))
    corrupted = await pool.fetchrow(READ, activity_id)
    diagnostic = f"{activity_id}: /data/first_half_seconds"
    try:
        if surface in ("catchup", "activity-templates"):
            app, log = server
            async with authenticated_client(app, PLAYER) as client:
                response = await client.get(f"/api/{surface}")
            assert response.status_code == 500, response.text
            assert diagnostic in "\n".join(log)
        else:
            with pytest.raises(ContentSchemaError, match=diagnostic):
                if surface == "worker":
                    await worker.advance_training_cycles()
                else:
                    await choose_training(PLAYER, activity_id, "fundamentals")
        assert await pool.fetchrow(READ, activity_id) == corrupted
    finally:
        await pool.execute(SAVE, activity_id, row["data"])


async def test_voice_insert_refuses_and_rolls_back_mentor_progress(
    reset_db_pool: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    pool = await db.get_pool()
    await prepare_voice(pool, PLAYER, "mentor")
    create = db_training.create_training_activity

    async def omit_duration(**kwargs) -> str:
        del kwargs["data"]["first_half_seconds"]
        return await create(**kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(db_training, "create_training_activity", omit_duration)
        with pytest.raises(ContentSchemaError, match=r"train_[0-9a-f]+: /data/first_half_seconds"):
            await voice_start(PLAYER, "mentor")

    assert await pool.fetchval("SELECT count(*) FROM training_activities WHERE player_id = $1", PLAYER) == 0
    assert (
        await pool.fetchval("SELECT count(*) FROM mentor_variant_learning_progress WHERE player_id = $1", PLAYER) == 0
    )
    assert (await voice_start(PLAYER, "mentor"))["activity_id"]


async def test_worker_rejects_invalid_merged_midpoint(
    reset_db_pool: str, push: AsyncMock, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    pool = await db.get_pool()
    await prepare_voice(pool, PLAYER, "ordinary")
    activity_id = (await voice_start(PLAYER, "ordinary"))["activity_id"]
    await pool.execute(DUE, activity_id)
    before = await pool.fetchrow(READ, activity_id)
    update = db_training.update_training_activity

    async def omit_prompt(row_id: str, state: TrainingState, data: dict) -> None:
        del data["decision_prompt"]
        await update(row_id, state, data)

    monkeypatch.setattr(db_training, "update_training_activity", omit_prompt)
    assert await worker.advance_training_cycles() == 0
    assert f"{activity_id}: /data/decision_prompt" in caplog.text
    assert await pool.fetchrow(READ, activity_id) == before
    push.assert_not_awaited()


async def feed_items(app: dict[str, str]) -> list[dict]:
    async with authenticated_client(app, PLAYER) as client:
        response = await client.get("/api/catchup")
    assert response.status_code == 200, response.text
    return response.json()["items"]


async def feed(app: dict[str, str], activity_id: str) -> dict:
    return next(item for item in await feed_items(app) if item["id"] == activity_id)


async def active_templates(app: dict[str, str]) -> list[dict]:
    async with authenticated_client(app, PLAYER) as client:
        response = await client.get("/api/activity-templates")
    assert response.status_code == 200, response.text
    training = next(group for group in response.json()["groups"] if group["type"] == "training")
    return [item for item in training["items"] if item["active"] is not None]


@pytest.mark.parametrize(
    ("route", "template_id", "title", "activity_type"),
    [
        ("http", "arcane_study", "Arcane Study", "spell_standard"),
        ("ordinary", "perception_drills", "Perception Drills", "skill_practice"),
        ("mentor", VARIANT, "Fixture Wide Swing", "technique_mentor_variant"),
        ("endurance", "endurance_training", "Endurance Training", "skill_practice"),
    ],
)
async def test_producer_rows_reach_the_midpoint(
    server: tuple[dict[str, str], deque[str]],
    push: AsyncMock,
    route: str,
    template_id: str,
    title: str,
    activity_type: str,
) -> None:
    app, _ = server
    pool = await db.get_pool()
    if route == "http":
        await seed_player(pool, player_id=PLAYER, class_="mage", location_id=training_location())
        await pool.execute("UPDATE players SET data = data || '{\"level\":3}' WHERE player_id = $1", PLAYER)
        await load_training_activity_types()
        async with authenticated_client(app, PLAYER) as client:
            response = await client.post(
                "/api/activities",
                json={"type": "training", "parameters": {"program_id": template_id, "spell_id": "arcane_hold_person"}},
            )
        assert response.status_code == 200, response.text
        receipt = response.json()
    else:
        await prepare_voice(pool, PLAYER, route)
        receipt = await start_program(PLAYER, template_id) if route == "endurance" else await voice_start(PLAYER, route)

    activity_id = receipt["activity_id"]
    assert activity_id.startswith("train_")
    row = await db_training.get_training_activity(activity_id)
    assert row is not None
    assert (row["id"], row["player_id"], row["activity_type"], row["state"]) == (
        activity_id,
        PLAYER,
        activity_type,
        "running_first_half",
    )
    assert row["state"] == receipt["state"]
    assert row["transition_at"] == datetime.fromisoformat(receipt.get("transition_at") or receipt["decision_at"])
    assert row["data"]["slot"] == "training"
    assert await worker.advance_training_cycles() == 0
    await pool.execute(
        "UPDATE training_activities SET created_at = NOW() - INTERVAL '30 minutes' WHERE id = $1", activity_id
    )

    running = await feed(app, activity_id)
    assert running["type"] == "in_progress"
    assert running["title"] == (title if route != "mentor" else "Training")
    assert 0 < running["progress"]["percentEstimate"] < 100
    [active] = await active_templates(app)
    assert (active["id"], active["name"], active["active"]["isAwaitingDecision"]) == (template_id, title, False)

    if route == "mentor":
        await assert_required(row, "variant_id", "ability_id", "cultural_attribution")
        await assert_bad_types(row, {"variant_id": False, "ability_id": False, "cultural_attribution": False})
    elif route == "http":
        assert row["data"]["spell_id"] == "arcane_hold_person"
        await assert_required(row, "spell_id")
        await assert_bad_types(row, {"spell_id": False})
        await pool.execute("UPDATE training_activities SET activity_type = 'spell_unknown' WHERE id = $1", activity_id)
        try:
            with pytest.raises(ContentSchemaError, match=f"{activity_id}: /activity_type:"):
                await db_training.get_training_activity(activity_id)
        finally:
            await pool.execute(
                "UPDATE training_activities SET activity_type = $2 WHERE id = $1", activity_id, activity_type
            )
    elif route == "endurance":
        assert row["data"]["skill"] is None
        await assert_required(row, "skill")
        await assert_bad_types(row, {"skill": False})
    else:
        await assert_required(
            row, "slot", "first_half_seconds", "program_id", "program_name", "stat", "dc", "mentor_id"
        )
        await assert_refused(row, [], "")
        await assert_bad_types(
            row,
            {
                "slot": "crafting",
                "program_id": False,
                "program_name": False,
                "stat": False,
                "dc": "12",
                "mentor_id": False,
                "first_half_seconds": "60",
            },
        )

    await seed_player(pool, player_id=OTHER_PLAYER, location_id=training_location())
    unrelated_id = (await start_program(OTHER_PLAYER))["activity_id"]
    unrelated = await pool.fetchrow(READ, unrelated_id)
    due = await pool.fetchval(DUE + " RETURNING transition_at", activity_id)
    assert await worker.advance_training_cycles() == 1
    waiting = await db_training.get_training_activity(activity_id)
    assert waiting is not None and waiting["state"] == "awaiting_decision"
    assert waiting["transition_at"] == due
    assert row["data"].items() <= waiting["data"].items()
    assert await pool.fetchrow(READ, unrelated_id) == unrelated
    push.assert_awaited_once()
    assert push.await_args is not None
    assert push.await_args.args == (
        PLAYER,
        f"{running['title']} — Decision Needed",
        waiting["data"]["decision_prompt"][:100],
    )
    assert await worker.advance_training_cycles() == 0
    pending = await feed(app, activity_id)
    assert pending["type"] == "pending_decision"
    assert datetime.fromisoformat(pending["timestamp"]) == due
    assert pending["decisionOptions"] == waiting["data"]["decision_options"]
    [active] = await active_templates(app)
    assert active["id"] == template_id
    assert active["active"]["isAwaitingDecision"] is True
    assert datetime.fromisoformat(active["active"]["resolveAtEstimate"]) == due
    if route == "ordinary":
        call = game_tools(make_context(PLAYER, location_id=training_location()).userdata, agent=DispatchAgent())
        query = await call("query_info", kind="training_programs")
        assert query["active_training"] == [
            {"id": activity_id, "activity_type": activity_type, "state": "awaiting_decision", "program_id": template_id}
        ]
        player = await db_queries.get_player(PLAYER)
        assert player is not None
        summary = build_speaker_context(PLAYER, player, [], [], [waiting])
        assert summary.activity == title
        await pool.execute("UPDATE training_activities SET state = 'initiated' WHERE id = $1", activity_id)
        try:
            with pytest.raises(ContentSchemaError, match=f"{activity_id}: /state:"):
                await db_training.get_training_activity(activity_id)
        finally:
            await pool.execute("UPDATE training_activities SET state = 'awaiting_decision' WHERE id = $1", activity_id)
        warm = format_training_section([waiting])
        assert warm is not None and activity_id in warm and waiting["data"]["decision_prompt"] in warm
        await assert_required(waiting, "decision_presented", "decision_prompt", "decision_options")
        await assert_bad_types(waiting, {"decision_presented": False, "decision_prompt": False, "decision_options": {}})
        await assert_refused(
            waiting,
            {**waiting["data"], "decision_options": [{"id": "fundamentals"}]},
            "decision_options/0/label",
        )


@pytest.fixture
def completion_narration(monkeypatch: pytest.MonkeyPatch) -> tuple[AsyncMock, list[tuple[str, list[str]]]]:
    prompts: list[tuple[str, list[str]]] = []

    async def narrate(outcome: dict, _player: dict, activity: dict) -> tuple[list[Segment], str, str]:
        prompts.append(build_narration_prompt(activity["activity_type"], outcome))
        segment = Segment("DM_NARRATOR", "neutral", "Your senses sharpen.")
        return [segment], segment.text, "Training complete."

    provider = AsyncMock(side_effect=narrate)
    monkeypatch.setattr(worker, "generate_activity_narration", provider)
    monkeypatch.setattr(worker, "generate_notification_hook", AsyncMock(return_value="Complete."))
    return provider, prompts


async def test_mentor_variant_completes_with_its_explicit_mentor(
    server: tuple[dict[str, str], deque[str]],
    monkeypatch: pytest.MonkeyPatch,
    push: AsyncMock,
    completion_narration: tuple[AsyncMock, list[tuple[str, list[str]]]],
) -> None:
    app, _ = server
    pool = await db.get_pool()
    await prepare_voice(pool, PLAYER, "mentor")
    activity_id = (await voice_start(PLAYER, "mentor"))["activity_id"]
    waiting = await reach_midpoint(pool, activity_id)
    data = waiting["data"]
    assert "program_id" not in data
    await choose_training(PLAYER, activity_id, data["decision_options"][0]["id"])

    speech = AsyncMock()
    monkeypatch.setattr(worker, "synthesize_segments", speech)
    await pool.execute(DUE, activity_id)
    assert await worker.advance_training_cycles() == 1
    complete = await db_training.get_training_activity(activity_id)
    assert complete is not None and complete["state"] == "complete"
    assert complete["data"]["mentor_id"] == data["mentor_id"]
    assert complete["data"]["cultural_attribution"] == data["cultural_attribution"]
    narrate, prompts = completion_narration
    narrate.assert_awaited_once()
    [(prompt, voices)] = prompts
    await assert_npc_prompt(data["mentor_id"], prompt, voices)
    assert data["cultural_attribution"] in prompt
    speech.assert_awaited_once()
    assert (await feed(app, activity_id))["type"] == "resolved"


async def test_retry_preserves_the_training_row_and_completes_once(
    server: tuple[dict[str, str], deque[str]],
    monkeypatch: pytest.MonkeyPatch,
    push: AsyncMock,
    completion_narration: tuple[AsyncMock, list[tuple[str, list[str]]]],
) -> None:
    app, _ = server
    pool = await db.get_pool()
    await prepare_voice(pool, PLAYER, "ordinary")
    activity_id = (await voice_start(PLAYER, "ordinary"))["activity_id"]
    waiting = await reach_midpoint(pool, activity_id)
    receipt = await choose_training(PLAYER, activity_id, "fundamentals")
    running = await db_training.get_training_activity(activity_id)
    assert running is not None and running["state"] == "running_second_half"
    assert running["transition_at"] == datetime.fromisoformat(receipt["completes_at"])
    assert running["data"]["decision_id"] == receipt["decision_id"] == "fundamentals"
    assert waiting["data"].items() <= running["data"].items()
    assert (await feed(app, activity_id))["type"] == "in_progress"
    await assert_required(running, "decision_id", "second_half_seconds", "micro_bonus")
    await assert_bad_types(running, {"decision_id": False, "second_half_seconds": "60", "micro_bonus": []})

    segment = Segment("DM_NARRATOR", "neutral", "Your senses sharpen.")
    narrate, prompts = completion_narration
    due = await pool.fetchval(DUE + " RETURNING transition_at", activity_id)
    initial = await db_queries.get_single_skill_advancement(PLAYER, "perception")

    async def tts_unavailable(segments: list[Segment], path: str) -> None:
        assert segments == [segment]
        cached = await db_training.get_training_activity(activity_id)
        assert cached is not None and cached["state"] == "running_second_half"
        assert cached["data"]["narration_summary"] == "Training complete."
        raise OSError("TTS unavailable")

    monkeypatch.setattr(worker, "synthesize_segments", tts_unavailable)
    assert await worker.advance_training_cycles() == 0
    cached = await db_training.get_training_activity(activity_id)
    assert cached is not None and cached["state"] == "running_second_half"
    assert cached["transition_at"] == due
    assert running["data"].items() <= cached["data"].items()
    assert cached["data"]["narration_text"] == segment.text
    assert cached["data"]["narration_segments"] == [asdict(segment)]
    program = await get_training_program(running["data"]["program_id"])
    assert program is not None
    assert running["data"]["mentor_id"] == program["mentor_id"] == "fixture_guide"
    [(prompt, voices)] = prompts
    await assert_npc_prompt(program["mentor_id"], prompt, voices)
    assert narrate.await_args is not None
    context = narrate.await_args.args[0]["narrative_context"]
    assert (context["training_skill"], context["training_stat"], context["mentor_id"]) == (
        "perception",
        "wisdom",
        program["mentor_id"],
    )
    assert narrate.await_args.args[2]["activity_type"] == "training_completion"
    assert (await feed(app, activity_id))["type"] == "in_progress"
    await assert_required(
        cached, "narration_text", "narration_segments", "narration_summary", "new_tier", "skill_advanced"
    )
    await assert_bad_types(
        cached,
        {
            "narration_text": False,
            "narration_summary": False,
            "narration_segments": {},
            "new_tier": False,
            "skill_advanced": "false",
        },
    )
    for present, absent in [
        ("narration_text", "narration_summary"),
        ("narration_summary", "narration_segments"),
        ("narration_segments", "narration_text"),
    ]:
        await assert_refused(cached, {**running["data"], present: cached["data"][present]}, absent)
    changed = {k: v for k, v in cached["data"].items() if k not in ("skill_advanced", "new_tier")}
    changed["advancement_detail"] = True
    await assert_refused(cached, changed, "advancement_detail")
    await assert_refused(
        cached,
        {**cached["data"], "narration_segments": [{"character": "DM_NARRATOR", "text": segment.text}]},
        "narration_segments/0/emotion",
    )
    before_retry = await db_queries.get_single_skill_advancement(PLAYER, "perception")
    assert before_retry["use_counter"] == initial["use_counter"] + 2

    speech = AsyncMock()
    monkeypatch.setattr(worker, "synthesize_segments", speech)
    assert await worker.advance_training_cycles() == 1
    assert speech.await_args is not None and speech.await_args.args[0] == [segment]
    narrate.assert_awaited_once()
    complete = await db_training.get_training_activity(activity_id)
    assert complete is not None and complete["state"] == "complete"
    assert complete["transition_at"] == due
    assert cached["data"].items() <= complete["data"].items()
    assert complete["data"]["counter_increment"] == 2
    advancement = await db_queries.get_single_skill_advancement(PLAYER, "perception")
    assert advancement["use_counter"] == before_retry["use_counter"]
    items = await feed_items(app)
    resolved = next(item for item in items if item["id"] == activity_id)
    assert (resolved["type"], resolved["title"], resolved["summary"]) == ("resolved", "Perception Drills", segment.text)
    assert resolved["hasAudio"] is True
    assert resolved["audioUrl"] == complete["data"]["narration_audio_url"]
    assert resolved["audioUrl"].endswith(f"/{activity_id}.mp3")
    assert all(item["type"] != "companion_idle" for item in items)
    assert await active_templates(app) == []
    assert await worker.advance_training_cycles() == 0
    await assert_required(complete, "counter_increment", "narration_audio_url")
    await assert_required(complete, "decision_id")
    await assert_bad_types(complete, {"counter_increment": "2", "narration_audio_url": False})
    without_cache = {
        key: value
        for key, value in complete["data"].items()
        if key not in ("narration_text", "narration_summary", "narration_segments")
    }
    await assert_refused(complete, without_cache, "narration_text")

    successor = (await voice_start(PLAYER, "ordinary"))["activity_id"]
    items = await feed_items(app)
    assert [item["id"] for item in items[:2]] == [activity_id, successor]
    await reach_midpoint(pool, successor)
    items = await feed_items(app)
    assert [item["id"] for item in items[:2]] == [successor, activity_id]
