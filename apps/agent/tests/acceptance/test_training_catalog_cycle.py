"""Carry the seeded Perception Drills program through HTTP, the DM and the worker."""

from contextlib import contextmanager
from dataclasses import asdict
from datetime import datetime
from unittest.mock import AsyncMock

import httpx
import pytest
from _zhael_fate_fixtures import game_tools
from acceptance._server import mint_server_jwt, start_server
from acceptance.seeds import seed_player
from sample_fixtures import make_context

import async_worker_training as worker
import db
import db_queries
import db_training
from activity_templates import build_narration_prompt
from dialogue_parser import Segment
from dispatch_agent import DispatchAgent
from training_rules import load_training_activity_types


async def test_perception_drills_fundamentals_advance_the_seeded_skill(
    reset_db_pool: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    player_id = "player_training_catalog_cycle"
    pool = await db.get_pool()
    await seed_player(pool, player_id=player_id, location_id="fixture_quay")
    await load_training_activity_types()
    starting = await db_queries.get_single_skill_advancement(player_id, "perception")

    headers = {"Authorization": f"Bearer {mint_server_jwt(player_id)}"}

    with contextmanager(start_server)(reset_db_pool) as server:
        async with httpx.AsyncClient(base_url=server["base_url"], headers=headers) as client:
            templates = await client.get("/api/activity-templates")
            assert templates.status_code == 200, templates.text
            training = next(group for group in templates.json()["groups"] if group["type"] == "training")
            template = next(item for item in training["items"] if item["id"] == "perception_drills")
            assert (template["name"], template["duration"], template["params"]) == (
                "Perception Drills",
                "5-8h",
                {"program_id": "perception_drills", "stat": "wisdom", "skill": "perception"},
            )
            response = await client.post(
                "/api/activities", json={"type": "training", "parameters": {"program_id": template["id"]}}
            )
            assert response.status_code == 200, response.text

    started = response.json()
    activity_id = started["activity_id"]
    row = await db_training.get_training_activity(activity_id)
    assert row is not None and row["state"] == started["state"] == "running_first_half"
    assert row["activity_type"] == "skill_practice"
    assert row["transition_at"] == datetime.fromisoformat(started["transition_at"])
    first = row["data"]
    assert 10_800 <= first["first_half_seconds"] <= 18_000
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
    assert midpoint["data"]["decision_prompt"] == (
        "You've hit a plateau. Drill the fundamentals, or experiment with advanced technique?"
    )
    assert midpoint["data"]["decision_options"] == [
        {"id": "fundamentals", "label": "Drill the fundamentals"},
        {"id": "advanced", "label": "Experiment with advanced technique"},
    ]

    call = game_tools(make_context(player_id, location_id="fixture_quay").userdata, agent=DispatchAgent())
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
