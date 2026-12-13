"""Carry the seeded Perception Drills program through HTTP, the DM and the worker."""

import asyncio
import json
from collections.abc import Iterator
from dataclasses import asdict
from datetime import datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import asyncpg
import httpx
import pytest
from _training_cycle_fixtures import training_location
from _zhael_fate_fixtures import game_tools
from acceptance._server import mint_server_jwt, start_server
from acceptance.first_episode_harness import EpisodeModel
from acceptance.seeds import seed_mentor_training_gates, seed_player, seed_warrior_owning_base
from livekit.agents import AgentSession, llm
from livekit.agents.llm import ToolError
from sample_fixtures import make_context, make_mock_room

import abilities
import async_worker_training as worker
import db
import db_queries
import db_training
import mentor_variant_progress
import mentor_variants
from activity_templates import build_narration_prompt
from dialogue_parser import Segment
from dispatch_agent import DispatchAgent
from training_rules import load_training_activity_types


async def test_perception_drills_fundamentals_advance_the_seeded_skill(
    training_server: dict[str, str], reset_db_pool: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    player_id = "player_training_catalog_cycle"
    pool = await db.get_pool()
    await seed_player(pool, player_id=player_id, location_id=training_location())
    await load_training_activity_types()
    starting = await db_queries.get_single_skill_advancement(player_id, "perception")

    headers = {"Authorization": f"Bearer {mint_server_jwt(player_id)}"}

    async with httpx.AsyncClient(base_url=training_server["base_url"], headers=headers) as client:
        templates = await client.get("/api/activity-templates")
        assert templates.status_code == 200, templates.text
        training = next(group for group in templates.json()["groups"] if group["type"] == "training")
        template = next(item for item in training["items"] if item["id"] == "perception_drills")
        assert (template["name"], template["duration"], template["params"]) == (
            "Perception Drills",
            "2-3h",
            {"program_id": "perception_drills", "stat": "wisdom", "skill": "perception"},
        )
        response = await client.post(
            "/api/activities", json={"type": "training", "parameters": {"program_id": template["id"]}}
        )
        assert response.status_code == 200, response.text

    started = response.json()
    activity_id = started["activity_id"]
    row = await db_training.get_training_activity(activity_id)
    assert row is not None and row["player_id"] == player_id
    assert_start(row, started, "skill_practice", "transition_at")
    await assert_readers(training_server, player_id, activity_id, "perception_drills")
    first = row["data"]
    assert {key: first[key] for key in ("program_id", "stat", "skill", "dc", "mentor_id")} == {
        "program_id": "perception_drills",
        "stat": "wisdom",
        "skill": "perception",
        "dc": 12,
        "mentor_id": "fixture_guide",
    }

    segment = Segment("DM_NARRATOR", "neutral", "The guild hall falls quiet.")
    expected_bonus = {"type": "fundamentals", "counter_bonus": 1}

    async def narrate(outcome: dict, player: dict, activity: dict) -> tuple[list[Segment], str, str]:
        prompt, _ = build_narration_prompt(activity["activity_type"], outcome)
        assert prompt
        context = outcome["narrative_context"]
        assert (context["training_stat"], context["training_skill"], context["dc"], context["mentor_id"]) == (
            "wisdom",
            "perception",
            12,
            "fixture_guide",
        )
        return [segment], segment.text, "Training complete."

    speech = AsyncMock()
    monkeypatch.setattr(worker, "generate_activity_narration", narrate)
    monkeypatch.setattr(worker, "synthesize_segments", speech)
    monkeypatch.setattr(worker, "generate_notification_hook", AsyncMock(return_value="Training complete."))
    monkeypatch.setattr(worker, "send_push_notification", AsyncMock())
    due = "UPDATE training_activities SET transition_at = NOW() - INTERVAL '1 second' WHERE id = $1"
    await pool.execute(due, activity_id)
    assert await worker.advance_training_cycles() == 1
    midpoint = await db_training.get_training_activity(activity_id)
    assert midpoint is not None and midpoint["state"] == "awaiting_decision"
    assert midpoint["data"]["decision_presented"] is True
    assert midpoint["data"]["decision_prompt"] == (
        "You've hit a plateau. Drill the fundamentals, or experiment with advanced technique?"
    )
    assert midpoint["data"]["decision_options"] == [
        {"id": "fundamentals", "label": "Drill the fundamentals"},
        {"id": "advanced", "label": "Experiment with advanced technique"},
    ]

    call = game_tools(make_context(player_id, location_id=training_location()).userdata, agent=DispatchAgent())
    decision = await call("resolve_activity", kind="training", id=activity_id, decision="fundamentals")
    assert (decision["activity_id"], decision["state"], decision["decision_id"]) == (
        activity_id,
        "running_second_half",
        "fundamentals",
    )
    seconds = decision["second_half_seconds"]
    assert 7_200 <= seconds <= 10_800
    assert decision["narration_cue"] == (
        f"Training resumes into its second half, with about {(seconds + 1800) // 3600} hours left."
    )
    running = await db_training.get_training_activity(activity_id)
    assert running is not None and running["transition_at"] == datetime.fromisoformat(decision["completes_at"])
    assert abs((running["transition_at"] - running["updated_at"]).total_seconds() - seconds) < 1
    assert running["data"]["micro_bonus"] == expected_bonus
    assert running["data"]["second_half_seconds"] == seconds
    assert running["data"]["decision_id"] == "fundamentals"
    assert running["data"]["program_id"] == PROGRAM

    await pool.execute(due, activity_id)
    assert await worker.advance_training_cycles() == 1
    complete = await db_training.get_training_activity(activity_id)
    assert complete is not None and complete["state"] == "complete"
    data = complete["data"]
    assert data["counter_increment"] == 2
    assert data["micro_bonus"] == expected_bonus
    assert data["narration_text"] == segment.text
    assert data["narration_segments"] == [asdict(segment)]
    assert data["narration_audio_url"].endswith(f"/{activity_id}.mp3")
    assert speech.await_args is not None and speech.await_args.args[0] == [segment]
    advancement = await db_queries.get_single_skill_advancement(player_id, "perception")
    assert advancement["use_counter"] == starting["use_counter"] + 2
    assert (
        await pool.fetchval("SELECT activity_id FROM training_cycle_accruals WHERE activity_id = $1", activity_id)
        == activity_id
    )

    restarted = await call("begin_activity", activity={"kind": "training", "program_id": "perception_drills"})
    next_id = restarted["activity_id"]
    assert next_id != activity_id
    next_cycle = await db_training.get_training_activity(next_id)
    assert next_cycle is not None and next_cycle["state"] == "running_first_half"


VARIANT = "fixture_wide_swing"
BASE = "warrior_cleaving_blow"
MENTOR = "fixture_mentor"
TYPES = ("skill_practice", "technique_mentor_variant")
PROGRAM = "perception_drills"


@pytest.fixture(autouse=True)
def isolate_content_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CONTENT_CACHE_PREFIX", f"training_catalog_cycle:{uuid4().hex}:")


@pytest.fixture(scope="module")
def training_server(migrated_db: str) -> Iterator[dict[str, str]]:
    async def author_bounds() -> dict[str, str]:
        conn = await asyncpg.connect(migrated_db)
        try:
            async with conn.transaction():
                originals = {}
                for activity_type in TYPES:
                    original = await conn.fetchval(
                        "SELECT data FROM training_activity_types WHERE id = $1", activity_type
                    )
                    originals[activity_type] = original
                    data = json.loads(original)
                    data.update(first_half_min_seconds=61, first_half_max_seconds=62)
                    await conn.execute(
                        "UPDATE training_activity_types SET data = $2 WHERE id = $1", activity_type, json.dumps(data)
                    )
            return originals
        finally:
            await conn.close()

    async def restore(originals: dict[str, str]) -> None:
        conn = await asyncpg.connect(migrated_db)
        try:
            await conn.executemany("UPDATE training_activity_types SET data = $2 WHERE id = $1", originals.items())
        finally:
            await conn.close()

    originals = asyncio.run(author_bounds())
    try:
        yield from start_server(migrated_db)
    finally:
        asyncio.run(restore(originals))


def assert_start(row: dict, receipt: dict, activity_type: str, receipt_clock: str) -> None:
    assert row["activity_type"] == activity_type
    assert row["state"] == receipt["state"] == "running_first_half"
    assert row["data"]["slot"] == "training"
    seconds = row["data"]["first_half_seconds"]
    assert type(seconds) is int and 61 <= seconds <= 62
    assert row["transition_at"] == row["created_at"] + timedelta(seconds=seconds)
    assert datetime.fromisoformat(receipt[receipt_clock]) == row["transition_at"]
    if receipt_clock == "decision_at":
        assert receipt["first_half_seconds"] == seconds


def authenticated_client(server: dict[str, str], player_id: str) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        base_url=server["base_url"], headers={"Authorization": f"Bearer {mint_server_jwt(player_id)}"}
    )


async def assert_readers(server: dict[str, str], player_id: str, activity_id: str, template_id: str) -> None:
    async with authenticated_client(server, player_id) as client:
        catchup = await client.get("/api/catchup")
        assert catchup.status_code == 200, catchup.text
        item = next(item for item in catchup.json()["items"] if item["id"] == activity_id)
        assert item["type"] == "in_progress"
        assert item["progress"]["resolveAtEstimate"]
        templates = await client.get("/api/activity-templates")
        assert templates.status_code == 200, templates.text
        training = next(group for group in templates.json()["groups"] if group["type"] == "training")
        template = next(item for item in training["items"] if item["id"] == template_id)
        assert template["active"]["resolveAtEstimate"]


async def prepare_voice(pool: asyncpg.Pool, player_id: str, route: str) -> None:
    if route == "mentor":
        await seed_warrior_owning_base(pool, player_id, BASE, location_id=training_location())
        await seed_mentor_training_gates(pool, player_id, MENTOR)
        await abilities.load_abilities()
        await mentor_variants.load_mentor_variants()
    else:
        await seed_player(pool, player_id=player_id, location_id=training_location())
    await load_training_activity_types()


async def voice_start(player_id: str, route: str) -> dict:
    session = make_context(player_id, location_id=training_location()).userdata
    call = game_tools(session, agent=DispatchAgent())
    with session._bind_authenticated_actor(player_id, 1, lambda *_: None):
        if route == "mentor":
            return await call("learn", kind="variant", id=VARIANT, source="")
        return await call("begin_activity", activity={"kind": "training", "program_id": PROGRAM})


@pytest.mark.parametrize("route", ["ordinary", "mentor"])
async def test_second_cycle_narrates_engine_refusal(reset_db_pool: str, route: str) -> None:
    pool = await db.get_pool()
    player_id = f"player_second_cycle_{route}"
    snapshot = "SELECT * FROM training_activities WHERE player_id = $1 ORDER BY id"
    agent = DispatchAgent()
    userdata = make_context(player_id, location_id=training_location(), room=make_mock_room()).userdata
    model = EpisodeModel(
        [
            ("query_info", {"kind": "training_programs", "target_id": None}),
            ("begin_activity", {"activity": {"kind": "training", "program_id": "combat_basics", "spell_id": None}}),
        ]
    )
    model.preamble = "I need to check what programs are available to you first, so I can start the right one with the correct details."

    def render(chat_ctx: llm.ChatContext) -> str:
        return next(
            item.output
            for item in chat_ctx.items
            if isinstance(item, llm.FunctionCallOutput) and model.calls.get(item.call_id) == "begin_activity"
        )

    model.render = render
    session = AgentSession(llm=model, userdata=userdata, max_tool_steps=5)
    try:
        await prepare_voice(pool, player_id, route)
        call = game_tools(userdata, agent=DispatchAgent())
        with userdata._bind_authenticated_actor(player_id, 1, lambda *_: None):
            catalog_without_cycle = await call("query_info", kind="training_programs", target_id=None)
        await voice_start(player_id, route)
        before = await pool.fetch(snapshot, player_id)
        await session.start(agent)
        before_begin: list[llm.ChatContext] = []
        chat = model.chat

        def capture_chat(**request: Any) -> llm.LLMStream:
            if len(model.calls) == 1 and request.get("tool_choice") != "none":
                before_begin.append(request["chat_ctx"].copy())
            return chat(**request)

        with patch.object(model, "chat", side_effect=capture_chat):
            with userdata._bind_authenticated_actor(player_id, 1, lambda *_: None):
                turn = await session.run(user_input="Let's begin the Combat Fundamentals training right now")

        preamble, query, query_result, begin, receipt, reply = [
            event.item for event in turn.events if event.type != "message" or event.item.role == "assistant"
        ]
        assert isinstance(preamble, llm.ChatMessage) and isinstance(reply, llm.ChatMessage)
        assert isinstance(query, llm.FunctionCall) and isinstance(begin, llm.FunctionCall)
        assert isinstance(query_result, llm.FunctionCallOutput) and isinstance(receipt, llm.FunctionCallOutput)
        assert preamble.text_content == model.preamble
        assert query.name == "query_info" and query_result.call_id == query.call_id
        assert begin.name == "begin_activity" and receipt.call_id == begin.call_id
        assert not query_result.is_error, query_result.output
        assert receipt.is_error, receipt.output
        assert reply.text_content == receipt.output

        (begin_context,) = before_begin
        (delivered_query,) = [
            item
            for item in begin_context.items
            if isinstance(item, llm.FunctionCallOutput) and item.call_id == query.call_id
        ]
        assert delivered_query.output == query_result.output
        programs = json.loads(delivered_query.output)
        assert programs == catalog_without_cycle
        assert await pool.fetch(snapshot, player_id) == before
        assert len(before) == 1
        active_name = (
            "Cleaving Blow, Spindle quay practice"
            if route == "mentor"
            else json.loads(before[0]["data"])["program_name"]
        )
        assert active_name != next(row["name"] for row in programs["programs"] if row["id"] == "combat_basics")
        assert receipt.output.startswith(f"Training slot is full. {active_name} is already in progress.")
        assert (
            "You cannot start another training cycle or switch programs until the current one completes."
            in receipt.output
        )
        assert "offer to check their current cycle" in receipt.output

        if route == "ordinary":
            instructions = "\n".join(
                item.text_content or ""
                for item in begin_context.items
                if isinstance(item, llm.ChatMessage) and item.role in ("system", "developer")
            )
            assert (
                'When the player names a training program and asks to start, call begin_activity with kind="training"'
                in instructions
            )
            assert "Only start when the player asks to start." in instructions
            assert "Call begin_activity even if a cycle is already in progress." in instructions
            assert "Narrate the result only after begin_activity returns." in instructions
            schemas = llm.ToolContext(agent.tools).parse_function_tools("openai", strict=True)
            begin_schema = next(schema["function"] for schema in schemas if schema["function"]["name"] == begin.name)
            assert "Call begin_activity even if a cycle is already in progress." in begin_schema["description"]
    finally:
        await session.aclose()
        await pool.execute("DELETE FROM players WHERE player_id = $1", player_id)


@pytest.mark.parametrize("route", ["ordinary", "mentor"])
async def test_registered_training_start(training_server: dict[str, str], reset_db_pool: str, route: str) -> None:
    pool = await db.get_pool()
    player_id = f"player_catalog_start_{route}"
    await prepare_voice(pool, player_id, route)
    try:
        receipt = await voice_start(player_id, route)
        row = await db_training.get_training_activity(receipt["activity_id"])
        assert row is not None and row["player_id"] == player_id
        if route == "mentor":
            assert_start(row, receipt, TYPES[1], "decision_at")
            assert (
                receipt["training_started"],
                receipt["ability_id"],
                receipt["mentor_id"],
                receipt["cycles_required"],
            ) == (VARIANT, BASE, MENTOR, 3)
            data = row["data"]
            assert (data["variant_id"], data["ability_id"], data["mentor_id"], data["cultural_attribution"]) == (
                VARIANT,
                BASE,
                MENTOR,
                "Spindle quay practice",
            )
            progress = await mentor_variant_progress.get_learning_progress(player_id, VARIANT, conn=pool)
            assert progress is not None and progress["cycles_completed"] == 0 and progress["cycles_required"] == 3
            template_id = VARIANT
        else:
            assert_start(row, receipt, TYPES[0], "decision_at")
            assert receipt["program_name"] == row["data"]["program_name"] == "Perception Drills"
            data = row["data"]
            assert (data["program_id"], data["stat"], data["skill"], data["dc"], data["mentor_id"]) == (
                PROGRAM,
                "wisdom",
                "perception",
                12,
                "fixture_guide",
            )
            template_id = PROGRAM
        await assert_readers(training_server, player_id, receipt["activity_id"], template_id)
    finally:
        await pool.execute("DELETE FROM players WHERE player_id = $1", player_id)


async def test_sql_start_roll_includes_both_bounds(training_server: dict[str, str], reset_db_pool: str) -> None:
    pool = await db.get_pool()
    async with pool.acquire() as conn, conn.transaction():
        started_at = await conn.fetchval("SELECT transaction_timestamp()")
        await conn.execute("SELECT setseed(0.42), pg_sleep(0.01)")
        cycles = [
            json.loads(await conn.fetchval("SELECT start_training_cycle($1)", activity_type)) for activity_type in TYPES
        ]
        assert [cycle["first_half_seconds"] for cycle in cycles] == [62, 61]
        for cycle in cycles:
            assert cycle["state"] == "running_first_half"
            assert datetime.fromisoformat(cycle["transition_at"]) == started_at + timedelta(
                seconds=cycle["first_half_seconds"]
            )


async def test_sql_start_refuses_absent_type(reset_db_pool: str) -> None:
    pool = await db.get_pool()
    before = await pool.fetchval("SELECT count(*) FROM training_activities")
    with pytest.raises(asyncpg.InvalidParameterValueError, match="Unknown training activity type"):
        async with pool.acquire() as conn, conn.transaction():
            await conn.fetchval("SELECT start_training_cycle($1)", "never_authored")
    assert await pool.fetchval("SELECT count(*) FROM training_activities") == before


@pytest.mark.parametrize("route", ["http", "ordinary", "mentor"])
async def test_missing_type_rolls_back_create(training_server: dict[str, str], reset_db_pool: str, route: str) -> None:
    pool = await db.get_pool()
    player_id = f"player_catalog_missing_{route}"
    await prepare_voice(pool, player_id, route)
    activity_type = TYPES[1] if route == "mentor" else TYPES[0]
    before = await mentor_variant_progress.get_learning_progress(player_id, VARIANT, conn=pool)
    original = await pool.fetchrow(
        "DELETE FROM training_activity_types WHERE id = $1 RETURNING id, data, created_at, updated_at", activity_type
    )
    assert original is not None
    try:
        if route == "http":
            async with authenticated_client(training_server, player_id) as client:
                response = await client.post(
                    "/api/activities", json={"type": "training", "parameters": {"program_id": PROGRAM}}
                )
            assert response.status_code == 500, response.text
        else:
            with pytest.raises(asyncpg.InvalidParameterValueError, match="Unknown training activity type"):
                await voice_start(player_id, route)
        assert await pool.fetchval("SELECT count(*) FROM training_activities WHERE player_id = $1", player_id) == 0
        assert await mentor_variant_progress.get_learning_progress(player_id, VARIANT, conn=pool) == before
    finally:
        await pool.execute(
            "INSERT INTO training_activity_types (id, data, created_at, updated_at) VALUES ($1, $2, $3, $4)",
            *original,
        )
        await pool.execute("DELETE FROM players WHERE player_id = $1", player_id)


async def test_variant_start_names_the_blocking_program(reset_db_pool: str) -> None:
    pool = await db.get_pool()
    player_id = "player_variant_blocked_by_program"
    snapshot = "SELECT * FROM training_activities WHERE player_id = $1 ORDER BY id"
    try:
        await prepare_voice(pool, player_id, "mentor")
        await voice_start(player_id, "ordinary")
        before = await pool.fetch(snapshot, player_id)
        session = make_context(player_id, location_id=training_location()).userdata
        call = game_tools(session, agent=DispatchAgent())
        with session._bind_authenticated_actor(player_id, 1, lambda *_: None), pytest.raises(ToolError) as refused:
            await call("learn", kind="variant", id=VARIANT, source="")
        program_name = json.loads(before[0]["data"])["program_name"]
        assert str(refused.value).startswith(f"Training slot is full. {program_name} is already in progress.")
        assert await pool.fetch(snapshot, player_id) == before
    finally:
        await pool.execute("DELETE FROM players WHERE player_id = $1", player_id)
