"""One persisted activity contract across the voice, HTTP, and worker boundaries."""

import json
from collections.abc import AsyncIterator
from contextlib import nullcontext
from typing import cast
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest
from acceptance._activity_shape_helpers import (
    ACTIVITIES,
    CATCHUP,
    SLOT_MIGRATION,
    TEMPLATES,
    assert_invalid_field,
    assert_npc_prompt,
    assert_visible,
    request,
    save,
    without_seeded_npc,
)
from acceptance._activity_shape_helpers import server as server
from acceptance.purification_harness import PurificationHarness, worker_services
from acceptance.test_artificer_slot_e2e import CRAFT, _begin, _craft_setup, _errand_setup, _post, _voice
from livekit.agents import ToolError

import async_worker
import db
import db_mutations
from async_worker_claim import claim_resolving, reset_stale_resolving
from db_activity_queries import get_activity, get_due_activities, get_player_activities
from db_inventory_snapshot import get_inventory_snapshot
from db_training import get_due_training_transitions
from recipes import get_recipe
from world_schema import ContentSchemaError


@pytest.fixture
async def purification(reset_db_pool: str) -> AsyncIterator[PurificationHarness]:
    harness = await PurificationHarness().start(location="fixture_quay")
    try:
        yield harness
    finally:
        await harness.close()


@pytest.fixture
async def crafter(reset_db_pool: str) -> AsyncIterator[str]:
    pool = await db.get_pool()
    player = f"shape_{uuid4().hex}"
    await _craft_setup(pool, player, "artificer", location_id="fixture_quay")
    try:
        yield player
    finally:
        await pool.execute("DELETE FROM players WHERE player_id=$1", player)


@pytest.fixture
async def errander(reset_db_pool: str) -> AsyncIterator[tuple[str, dict]]:
    pool = await db.get_pool()
    player = f"shape_{uuid4().hex}"
    errand = await _errand_setup(pool, player, location_id="fixture_quay", destination="fixture_outer_quay")
    try:
        yield player, errand
    finally:
        await pool.execute("DELETE FROM players WHERE player_id=$1", player)


@pytest.mark.parametrize("via", ["http", "voice"])
async def test_timed_producers_are_visible(server, crafter: str, errander: tuple[str, dict], via: str, rolls) -> None:
    app, _ = server
    errand_owner, params = errander
    for player, kind, parameters in [(crafter, "crafting", CRAFT), (errand_owner, "companion_errand", params)]:
        assert await get_player_activities(player, status="in_progress") == []
        assert await get_activity(f"missing_{player}") is None
        if via == "http":
            response = await _post(app, player, kind, parameters)
            assert response.status_code == 200, response.text
            receipt = response.json()
        else:
            receipt = await _begin(player, kind, parameters, location_id="fixture_quay")
        await assert_visible(app, player, receipt["activity_id"], kind)
        templates = await request(app, player, TEMPLATES)
        assert templates.status_code == 200, templates.text
        target = parameters.get("recipe_id") or parameters["errand_type"]
        group = next(group for group in templates.json()["groups"] if group["type"] == kind)
        assert next(item["active"] for item in group["items"] if item["id"] == target)
        activity_id = receipt["activity_id"]
        (listed,) = await get_player_activities(player, status="in_progress")
        assert listed["id"] == activity_id and listed["activity_type"] == kind
        assert await get_player_activities(player, status="resolved") == []
        await db_mutations.update_activity(activity_id, {"resolve_at": "2000-01-01T00:00:00Z"})
        due = {row["id"]: row for row in await get_due_activities()}
        assert due[activity_id]["player_id"] == player
        if via == "voice" and kind == "companion_errand":
            with rolls({20: 14}):
                outcome = await _voice(player, "fixture_quay")("resolve_activity", kind=kind, id=activity_id)
            resolved = await get_activity(activity_id)
            assert resolved is not None and resolved["status"] == "resolved"
            assert resolved["outcome"] == outcome
            assert resolved["narration_audio_url"] is None


async def test_purification_is_visible_until_due(server, purification: PurificationHarness) -> None:
    app, _ = server
    activity_id = (await purification.begin())["activity_id"]
    await assert_visible(app, purification.pid, activity_id, "purification")
    await purification.due(activity_id)
    due = {row["id"]: row for row in await get_due_activities()}
    assert due[activity_id]["parameters"]["item_id"] == purification.item


@pytest.mark.parametrize("surface", ["list", "detail", "catchup", "templates", "agent", "progress", "due"])
async def test_readers_refuse_renamed_purification_item(
    server, purification: PurificationHarness, surface: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, log = server
    activity_id = (await purification.begin(1))["activity_id"]
    usable_id = (await purification.begin(1))["activity_id"]
    activity = await purification.activity(activity_id)
    data = {key: value for key, value in activity.items() if key not in ("id", "player_id")}
    params = data["parameters"]
    params["item"] = params.pop("item_id")
    await save(activity_id, data)

    paths = {
        "list": f"{ACTIVITIES}?status=in_progress",
        "detail": f"{ACTIVITIES}/{activity_id}",
        "catchup": CATCHUP,
        "templates": TEMPLATES,
    }
    diagnostic = f"{activity_id}: /parameters/item_id"
    if surface in paths:
        response = await request(app, purification.pid, paths[surface])
        assert response.status_code == 500, response.text
        assert diagnostic in "\n".join(log)
    else:
        if surface == "progress":
            provider = AsyncMock(return_value=["The work begins."])
            monkeypatch.setattr(async_worker, "generate_progress_snippets", provider)
            # Keep the valid sibling out of the progress batch so a call can only be for the corrupt row.
            await db_mutations.update_activity(usable_id, {"progress_stages": []})
        if surface == "due":
            await purification.due(activity_id)
            await purification.due(usable_id)
        with pytest.raises(ContentSchemaError, match=diagnostic):
            if surface == "agent":
                await get_player_activities(purification.pid)
            else:
                with worker_services():
                    await async_worker.resolve_due_activities()
        if surface == "progress":
            provider.assert_not_awaited()
            pool = await db.get_pool()
            assert not await pool.fetchval(
                "SELECT data ? 'progress_stages' FROM async_activities WHERE id=$1", activity_id
            )


async def test_registered_errand_resolution_refuses_renamed_destination(errander: tuple[str, dict]) -> None:
    player, params = errander
    activity_id = (await _begin(player, "companion_errand", params, location_id="fixture_quay"))["activity_id"]
    pool = await db.get_pool()
    await pool.execute("UPDATE async_activities SET data=data #- '{parameters,destination}' WHERE id=$1", activity_id)
    with pytest.raises(ContentSchemaError, match=f"{activity_id}: /parameters/destination"):
        await _voice(player, "fixture_quay")("resolve_activity", kind="companion_errand", id=activity_id)


@pytest.mark.parametrize("kind", ["crafting", "companion_errand", "purification"])
async def test_voice_insert_refuses_corrupt_payload(
    crafter: str,
    errander: tuple[str, dict],
    purification: PurificationHarness,
    kind: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    errand_owner, errand = errander
    player, args, missing = {
        "crafting": (crafter, CRAFT, "recipe_id"),
        "companion_errand": (errand_owner, errand, "destination"),
        "purification": (purification.pid, {"item_id": purification.item, "quantity": 1}, "quantity"),
    }[kind]
    before = await get_inventory_snapshot(player)
    real_insert = db_mutations.create_async_activity

    async def insert(owner: str, data: dict, **kwargs) -> str:
        del data["parameters"][missing]
        return await real_insert(owner, data, **kwargs)

    with monkeypatch.context() as patcher:
        patcher.setattr(db_mutations, "create_async_activity", insert)
        with pytest.raises(ContentSchemaError, match=f"activity_[a-f0-9]+: /parameters/{missing}"):
            await _begin(player, kind, args, location_id="fixture_quay")
    assert await get_inventory_snapshot(player) == before
    assert await get_player_activities(player) == []
    receipt = await _begin(player, kind, args, location_id="fixture_quay")
    assert (await get_player_activities(player))[0]["id"] == receipt["activity_id"]


async def test_worker_retry_preserves_cache_and_collection_releases_result(
    server, crafter: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, _ = server
    activity_id = (await _begin(crafter, "crafting", CRAFT, location_id="fixture_quay"))["activity_id"]
    progress = AsyncMock(return_value=["Oak chips fall.", "The handle takes shape."])
    monkeypatch.setattr(async_worker, "generate_progress_snippets", progress)
    await async_worker.resolve_due_activities()
    feed = await request(app, crafter, CATCHUP)
    assert feed.status_code == 200, feed.text
    item = next(item for item in feed.json()["items"] if item["id"] == activity_id)
    assert item["progress"]["progressText"] in progress.return_value

    await db_mutations.update_activity(activity_id, {"resolve_at": "2000-01-01T00:00:00Z"})
    claims = []
    prompts: list[tuple[str, list[str]]] = []

    async def synthesize(*_args: object) -> None:
        claimed = await get_activity(activity_id)
        assert claimed is not None and claimed["status"] == "resolving"
        assert await reset_stale_resolving() == 0
        await assert_visible(app, crafter, activity_id, "crafting")
        if not claims:
            await assert_invalid_field(server, crafter, claimed, "resolving_at")
        claims.append(claimed)
        http = await request(app, crafter, f"{ACTIVITIES}/{activity_id}")
        assert not ({"slot", "resolving_at", "resolve_attempts", "narration_segments"} & http.json().keys())
        if len(claims) == 1:
            raise ValueError("offline TTS")

    with worker_services(craft_face=14, prompts=prompts), patch.object(async_worker, "synthesize_segments", synthesize):
        await async_worker.resolve_due_activities()
        retry = await get_activity(activity_id)
        assert retry is not None and retry["status"] == "in_progress"
        assert retry["resolve_attempts"] == 1 and "resolving_at" not in retry
        assert len(claims) == 1
        assert retry["outcome"]["narrative_context"]["roll"] == 14
        assert retry["outcome"] == claims[0]["outcome"]
        assert retry["narration_segments"] == claims[0]["narration_segments"]
        async with db.transaction() as conn:
            assert await claim_resolving(activity_id, conn)
            await db_mutations.update_activity(activity_id, {"resolving_at": "2000-01-01T00:00:00Z"}, conn=conn)
        await async_worker.resolve_due_activities()

    [(prompt, voices)] = prompts
    recipe = await get_recipe(CRAFT["recipe_id"])
    assert recipe is not None
    npc_id = recipe["crafting_npc_id"]
    assert claims[0]["parameters"]["npc_id"] == npc_id
    await assert_npc_prompt(npc_id, prompt, voices, crafting=True)
    assert len(claims) == 2
    assert claims[0]["outcome"] == claims[1]["outcome"]
    assert claims[0]["narration_segments"] == claims[1]["narration_segments"]
    resolved = await get_activity(activity_id)
    assert resolved is not None and resolved["status"] == "resolved"
    assert "resolving_at" not in resolved and "resolve_attempts" not in resolved
    assert resolved["narration_audio_url"].endswith(f"{activity_id}.mp3")
    response = await request(app, crafter, CATCHUP)
    assert response.status_code == 200, response.text
    item = next(item for item in response.json()["items"] if item["id"] == activity_id)
    assert item["audioUrl"] == resolved["narration_audio_url"]
    assert item["decisionOptions"] == resolved["decision_options"]
    await assert_invalid_field(server, crafter, resolved, "decision_options", null=True)
    await assert_invalid_field(server, crafter, resolved, "outcome", null=True)
    before = await get_inventory_snapshot(crafter)

    decision = await request(app, crafter, f"{ACTIVITIES}/{activity_id}/decide", "keep")
    assert decision.status_code == 200, decision.text
    response_snapshot = decision.json()
    assert response_snapshot["status"] == "collected"
    assert not any(entry["id"] == "club_wooden" for entry in before["inventory"])
    assert any(
        entry["id"] == "club_wooden" and entry["slot_info"]["quantity"] == 1 for entry in response_snapshot["inventory"]
    )
    collected = await get_activity(activity_id)
    assert collected is not None and (collected["status"], collected["decision"]) == ("collected", "keep")
    assert collected["outcome"]["narrative_context"]["npc_id"] == npc_id
    assert collected["outcome"] == resolved["outcome"]
    await assert_invalid_field(server, crafter, collected, "decision")


@pytest.mark.parametrize("queued", ["fresh", "legacy", "explicit", "workspace", "invalid", "unseeded"])
async def test_http_craft_resolves_with_the_persisted_narrator(
    server, crafter: str, queued: str, caplog: pytest.LogCaptureFixture
) -> None:
    app, _ = server
    response = await _post(app, crafter, "crafting", CRAFT)
    assert response.status_code == 200, response.text
    activity_id = response.json()["activity_id"]
    started = await get_activity(activity_id)
    assert started is not None
    parameters = dict(started["parameters"])
    recipe = await get_recipe(CRAFT["recipe_id"])
    assert recipe is not None
    expected_npc = recipe["crafting_npc_id"]
    assert parameters["npc_id"] == expected_npc
    if queued == "legacy":
        del parameters["npc_id"]
    elif queued == "explicit":
        assert expected_npc != "fixture_guide"
        expected_npc = parameters["npc_id"] = "fixture_guide"
    elif queued == "workspace":
        parameters["workspace_access"] = []
    elif queued == "invalid":
        parameters["npc_id"] = "missing_crafting_narrator"
    updates: dict = {"resolve_at": "2000-01-01T00:00:00Z"}
    if queued != "fresh":
        updates["parameters"] = parameters
    await db_mutations.update_activity(activity_id, updates)

    prompts: list[tuple[str, list[str]]] = []
    npc = without_seeded_npc(expected_npc) if queued == "unseeded" else nullcontext()
    async with npc:
        with worker_services(prompts=prompts):
            tts = cast(AsyncMock, async_worker.synthesize_segments)
            completed = await async_worker.resolve_due_activities()
            if completed:
                assert await async_worker.resolve_due_activities() == 0
    resolved = await get_activity(activity_id)
    assert resolved is not None
    if queued in ("invalid", "unseeded"):
        assert resolved["status"] == "in_progress"
        assert completed == 0
        assert not resolved["outcome"]
        assert activity_id in caplog.text and parameters["npc_id"] in caplog.text
        collection = await request(app, crafter, f"{ACTIVITIES}/{activity_id}/decide", "keep")
        assert collection.status_code == 400, collection.text
        assert not prompts
        tts.assert_not_awaited()
        return
    assert resolved["status"] == "resolved", caplog.text
    assert completed == 1
    tts.assert_awaited_once()

    assert resolved["outcome"]["narrative_context"]["npc_id"] == expected_npc
    assert resolved["parameters"] == parameters
    if queued == "workspace":
        assert resolved["outcome"]["narrative_context"]["gate"] == "workspace"
    assert not any(activity_id in record.message and "retry" in record.message for record in caplog.records)
    [(prompt, voices)] = prompts
    await assert_npc_prompt(expected_npc, prompt, voices, crafting=True)


@pytest.mark.parametrize("via", ["http", "voice"])
async def test_missing_recipe_narrator_refuses_start_without_spending(server, crafter: str, via: str) -> None:
    app, _ = server
    pool = await db.get_pool()
    recipe = await get_recipe(CRAFT["recipe_id"])
    assert recipe is not None
    npc_id = recipe["crafting_npc_id"]
    inventory = await get_inventory_snapshot(crafter)
    activities = await get_player_activities(crafter)
    read_favor = "SELECT data->'divine_favor' FROM players WHERE player_id=$1"
    favor = await pool.fetchval(read_favor, crafter)

    async with without_seeded_npc(npc_id):
        if via == "http":
            response = await _post(app, crafter, "crafting", CRAFT)
            assert response.status_code == 400, response.text
            message = response.json()["error"]
        else:
            with pytest.raises(ToolError) as refused:
                await _begin(crafter, "crafting", CRAFT, location_id="fixture_quay")
            message = str(refused.value)
        assert CRAFT["recipe_id"] in message and npc_id in message
        assert await get_inventory_snapshot(crafter) == inventory
        assert await get_player_activities(crafter) == activities
        assert await pool.fetchval(read_favor, crafter) == favor

    if via == "http":
        response = await _post(app, crafter, "crafting", CRAFT)
        assert response.status_code == 200, response.text
    else:
        assert (await _begin(crafter, "crafting", CRAFT, location_id="fixture_quay"))["activity_id"]


@pytest.mark.parametrize(
    "mutation,field",
    [
        ("rename", "/parameters/recipe_id"),
        ("unexpected", "/bogus"),
        ("legacy", "/activity_type"),
        ("no-discriminator", "/type"),
        ("null", "/parameters/recipe_id"),
    ],
)
async def test_both_adapters_refuse_invalid_craft_row(server, crafter: str, mutation: str, field: str) -> None:
    app, log = server
    activity_id = (await _begin(crafter, "crafting", CRAFT, location_id="fixture_quay"))["activity_id"]
    row = await get_activity(activity_id)
    assert row is not None
    data = {key: value for key, value in row.items() if key not in ("id", "player_id")}
    if mutation == "rename":
        data["parameters"]["recipe"] = data["parameters"].pop("recipe_id")
    elif mutation == "unexpected":
        data.pop("narration_text")
        data["bogus"] = None
    elif mutation == "legacy":
        data["activity_type"] = "training"
    elif mutation == "no-discriminator":
        del data["activity_type"]
    else:
        data["parameters"]["recipe_id"] = None
    await save(activity_id, data)
    diagnostic = f"{activity_id}: {field}"
    with pytest.raises(ContentSchemaError, match=diagnostic):
        await get_player_activities(crafter)
    response = await request(app, crafter, ACTIVITIES)
    assert response.status_code == 500, response.text
    assert diagnostic in "\n".join(log)


@pytest.mark.parametrize("status", ["resolved", "collected"])
async def test_migration_preserves_legacy_errands(server, errander: tuple[str, dict], status: str, rolls) -> None:
    app, _ = server
    player, parameters = errander
    activity_id = (await _begin(player, "companion_errand", parameters, location_id="fixture_quay"))["activity_id"]
    await db_mutations.update_activity(activity_id, {"resolve_at": "2000-01-01T00:00:00Z"})
    with rolls({20: 14}):
        await _voice(player, "fixture_quay")("resolve_activity", kind="companion_errand", id=activity_id)

    row = await get_activity(activity_id)
    assert row is not None and row["status"] == "resolved"
    decision = row["decision_options"][0]["id"]
    data = {key: value for key, value in row.items() if key not in ("id", "player_id", "slot")}
    if status == "collected":
        data.update(status=status, decision=decision)
    await save(activity_id, data)
    pool = await db.get_pool()
    await pool.execute(SLOT_MIGRATION.read_text())

    if status == "resolved":
        response = await request(app, player, CATCHUP)
        assert response.status_code == 200, response.text
        item = next(item for item in response.json()["items"] if item["id"] == activity_id)
        assert item["type"] == "pending_decision"
        collected = await request(app, player, f"{ACTIVITIES}/{activity_id}/decide", decision)
        assert collected.status_code == 200, collected.text
        assert collected.json()["status"] == "collected"
    else:
        response = await request(app, player, ACTIVITIES)
        assert response.status_code == 200, response.text
        listed = next(activity for activity in response.json()["activities"] if activity["id"] == activity_id)
        assert listed == {"id": activity_id, **data}


async def test_migration_preserves_due_legacy_training(crafter: str) -> None:
    activity_id = f"train_{uuid4().hex}"
    pool = await db.get_pool()
    await pool.execute(
        """
        INSERT INTO training_activities (id, player_id, activity_type, state, transition_at, data)
        VALUES ($1, $2, 'skill_practice', 'running_first_half', NOW() - INTERVAL '1 minute', $3)
        """,
        activity_id,
        crafter,
        json.dumps(
            {
                "program_id": "perception_drills",
                "program_name": "Perception Drills",
                "first_half_seconds": 7200,
                "stat": "wisdom",
                "skill": "perception",
                "dc": 12,
                "mentor_id": "fixture_guide",
            }
        ),
    )
    await pool.execute(SLOT_MIGRATION.read_text())
    due = next(row for row in await get_due_training_transitions() if row["id"] == activity_id)
    assert due["data"]["slot"] == "training"
    assert due["data"]["first_half_seconds"] == 7200
