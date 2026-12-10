"""One persisted activity contract across the voice, HTTP, and worker boundaries."""

import json
from collections import deque
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
import pytest
from acceptance._server import mint_server_jwt, start_server
from acceptance.purification_harness import PurificationHarness, worker_services
from acceptance.seeds import seed_player
from acceptance.test_artificer_slot_e2e import CRAFT, _begin, _craft_setup, _errand_setup, _post, _voice

import async_worker
import companion_idle
import db
import db_mutations
from async_worker_claim import claim_resolving, reset_stale_resolving
from db_activity_queries import get_activity, get_due_activities, get_player_activities
from db_inventory_snapshot import get_inventory_snapshot
from db_training import get_due_training_transitions
from world_schema import ContentSchemaError

pytestmark = pytest.mark.shipped_pack_pending

ACTIVITIES = "/api/activities"
CATCHUP = "/api/catchup"
TEMPLATES = "/api/activity-templates"
SLOT_MIGRATION = Path(__file__).resolve().parents[4] / "scripts/migrations/093_backfill_activity_slots.sql"


@pytest.fixture(scope="module")
def server(migrated_db: str) -> Iterator[tuple[dict[str, str], deque[str]]]:
    log: deque[str] = deque(maxlen=200)
    for app in start_server(migrated_db, log_tail=log):
        yield app, log


@pytest.fixture
async def purification(reset_db_pool: str) -> AsyncIterator[PurificationHarness]:
    harness = await PurificationHarness().start()
    try:
        yield harness
    finally:
        await harness.close()


@pytest.fixture
async def crafter(reset_db_pool: str) -> AsyncIterator[str]:
    pool = await db.get_pool()
    player = f"shape_{uuid4().hex}"
    await _craft_setup(pool, player, "artificer")
    try:
        yield player
    finally:
        await pool.execute("DELETE FROM players WHERE player_id=$1", player)


@pytest.fixture
async def errander(reset_db_pool: str) -> AsyncIterator[tuple[str, dict]]:
    pool = await db.get_pool()
    player = f"shape_{uuid4().hex}"
    errand = await _errand_setup(pool, player)
    try:
        yield player, errand
    finally:
        await pool.execute("DELETE FROM players WHERE player_id=$1", player)


@pytest.fixture
async def idle_pool(reset_db_pool: str) -> AsyncIterator[None]:
    pool = await db.get_pool()
    system_existed = await pool.fetchval("SELECT EXISTS(SELECT FROM players WHERE player_id='system')")
    if not system_existed:
        await seed_player(pool, player_id="system")
    response = SimpleNamespace(
        content=[SimpleNamespace(type="text", text="The fire cracks.\nThe coals settle.")],
        usage=SimpleNamespace(input_tokens=0, output_tokens=0),
    )
    try:
        with (
            patch.object(companion_idle._client.messages, "create", AsyncMock(return_value=response)),
            patch.object(companion_idle, "synthesize_to_file", AsyncMock(side_effect=ValueError("offline TTS"))),
        ):
            yield
    finally:
        if not system_existed:
            await pool.execute("DELETE FROM players WHERE player_id='system'")


async def request(app: dict[str, str], player: str, path: str, decision: str | None = None) -> httpx.Response:
    async with httpx.AsyncClient(base_url=app["base_url"], timeout=10) as client:
        headers = {"Authorization": f"Bearer {mint_server_jwt(player_id=player)}"}
        if decision is None:
            return await client.get(path, headers=headers)
        return await client.post(path, headers=headers, json={"decision_id": decision})


async def save(activity_id: str, data: dict) -> None:
    pool = await db.get_pool()
    await pool.execute("UPDATE async_activities SET data=$2 WHERE id=$1", activity_id, json.dumps(data))


async def assert_invalid_field(
    server: tuple[dict[str, str], deque[str]], player: str, row: dict, field: str, *, null: bool = False
) -> None:
    app, log = server
    activity_id = row["id"]
    data = {key: value for key, value in row.items() if key not in ("id", "player_id")}
    corrupted = dict(data)
    if null:
        corrupted[field] = None
    else:
        del corrupted[field]
    await save(activity_id, corrupted)
    try:
        diagnostic = f"{activity_id}: /{field}"
        with pytest.raises(ContentSchemaError, match=diagnostic):
            await get_activity(activity_id)
        response = await request(app, player, f"{ACTIVITIES}/{activity_id}")
        assert response.status_code == 500, response.text
        assert diagnostic in "\n".join(log)
    finally:
        await save(activity_id, data)


async def assert_visible(app: dict[str, str], player: str, activity_id: str, kind: str) -> None:
    listing = await request(app, player, f"{ACTIVITIES}?status=in_progress")
    assert listing.status_code == 200, listing.text
    row = next(row for row in listing.json()["activities"] if row["id"] == activity_id)
    assert (row["activity_type"], row["status"]) == (kind, "in_progress")
    detail = await request(app, player, f"{ACTIVITIES}/{activity_id}")
    assert detail.status_code == 200, detail.text
    assert detail.json() == row
    feed = await request(app, player, CATCHUP)
    assert feed.status_code == 200, feed.text
    item = next(item for item in feed.json()["items"] if item["id"] == activity_id)
    assert item["activityType"] == kind
    if kind == "purification":
        assert (item["title"], item["summary"]) == ("Purification", "Purification")
    assert activity_id not in {row["id"] for row in await get_due_activities()}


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
            receipt = await _begin(player, kind, parameters)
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
                outcome = await _voice(player)("resolve_activity", kind=kind, id=activity_id)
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


@pytest.mark.parametrize("malformed", [False, True], ids=["heard", "malformed"])
async def test_idle_clip_uses_its_existing_read_surfaces(server, idle_pool: None, malformed: bool) -> None:
    app, _ = server
    companion = "companion_kael"
    (clip,) = await companion_idle.generate_idle_pool(companion, count=1)
    activity_id = clip["id"]
    pool = await db.get_pool()
    try:
        listing = await request(app, "system", ACTIVITIES)
        assert listing.status_code == 200, listing.text
        row = next(row for row in listing.json()["activities"] if row["id"] == activity_id)
        assert row == {**clip, "type": "idle_clip"}
        assert row["audio_url"] is None
        assert activity_id not in {row["id"] for row in await get_due_activities()}
        feed = await request(app, "system", CATCHUP)
        assert feed.status_code == 200, feed.text
        assert activity_id not in {item["id"] for item in feed.json()["items"]}
        if malformed:
            await pool.execute("UPDATE async_activities SET data=data - 'text' WHERE id=$1", activity_id)
            with pytest.raises(ContentSchemaError, match=f"{activity_id}: /text"):
                await companion_idle.get_idle_clip(companion, "system")
            assert (
                await pool.fetchval("SELECT data->>'heard' FROM async_activities WHERE id=$1", activity_id) == "false"
            )
        else:
            heard = await companion_idle.get_idle_clip(companion, "system")
            assert heard is not None and heard["id"] == activity_id
            stored = await get_activity(activity_id)
            assert stored is not None and stored["heard"] is True
            assert await companion_idle.get_idle_clip(companion, "system") is None
    finally:
        await pool.execute("DELETE FROM async_activities WHERE id=$1", activity_id)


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
    activity_id = (await _begin(player, "companion_errand", params))["activity_id"]
    pool = await db.get_pool()
    await pool.execute("UPDATE async_activities SET data=data #- '{parameters,destination}' WHERE id=$1", activity_id)
    with pytest.raises(ContentSchemaError, match=f"{activity_id}: /parameters/destination"):
        await _voice(player)("resolve_activity", kind="companion_errand", id=activity_id)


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
            await _begin(player, kind, args)
    assert await get_inventory_snapshot(player) == before
    assert await get_player_activities(player) == []
    receipt = await _begin(player, kind, args)
    assert (await get_player_activities(player))[0]["id"] == receipt["activity_id"]


async def test_idle_batch_refuses_second_clip_before_storing_any(
    idle_pool: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen = []
    original = companion_idle.activity_data

    def remove_text(clip_id: str, data: dict) -> dict:
        seen.append(clip_id)
        if len(seen) == 2:
            del data["text"]
        return original(clip_id, data)

    monkeypatch.setattr(companion_idle, "activity_data", remove_text)
    pool = await db.get_pool()
    before = await get_player_activities("system")
    with pytest.raises(ContentSchemaError, match=r"idle_[a-f0-9]+: /text"):
        await companion_idle.generate_idle_pool("companion_kael", count=2)
    assert len(seen) == 2
    assert await get_player_activities("system") == before
    assert await pool.fetchval("SELECT count(*) FROM async_activities WHERE id=ANY($1)", seen) == 0


async def test_worker_retry_preserves_cache_and_collection_releases_result(
    server, crafter: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, _ = server
    activity_id = (await _begin(crafter, "crafting", CRAFT))["activity_id"]
    progress = AsyncMock(return_value=["Oak chips fall.", "The handle takes shape."])
    monkeypatch.setattr(async_worker, "generate_progress_snippets", progress)
    await async_worker.resolve_due_activities()
    feed = await request(app, crafter, CATCHUP)
    assert feed.status_code == 200, feed.text
    item = next(item for item in feed.json()["items"] if item["id"] == activity_id)
    assert item["progress"]["progressText"] in progress.return_value

    await db_mutations.update_activity(activity_id, {"resolve_at": "2000-01-01T00:00:00Z"})
    claims = []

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

    with worker_services(craft_face=14), patch.object(async_worker, "synthesize_segments", synthesize):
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
    await assert_invalid_field(server, crafter, collected, "decision")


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
    activity_id = (await _begin(crafter, "crafting", CRAFT))["activity_id"]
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
    activity_id = (await _begin(player, "companion_errand", parameters))["activity_id"]
    await db_mutations.update_activity(activity_id, {"resolve_at": "2000-01-01T00:00:00Z"})
    with rolls({20: 14}):
        await _voice(player)("resolve_activity", kind="companion_errand", id=activity_id)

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
                "mentor_id": "guildmaster_torin",
            }
        ),
    )
    await pool.execute(SLOT_MIGRATION.read_text())
    due = next(row for row in await get_due_training_transitions() if row["id"] == activity_id)
    assert due["data"]["slot"] == "training"
    assert due["data"]["first_half_seconds"] == 7200
