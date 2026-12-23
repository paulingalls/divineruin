"""Apply an artifact with the deployed migrate image while the readers stay up."""

import asyncio
import json
import os
from collections import deque
from contextlib import closing
from pathlib import Path

import asyncpg
import httpx
import pytest
from _training_cycle_fixtures import training_location
from _zhael_fate_fixtures import game_tools
from acceptance._server import start_server
from acceptance.content_plan_state import catalog_lines, snapshot
from acceptance.release_pickup_editions import (
    change_creation_race,
    change_divine_voice,
    change_training_bonus,
    edition,
    template_edition,
)
from acceptance.release_pickup_operator import Operator
from acceptance.release_pickup_operator import operator as operator
from acceptance.release_pickup_operator import pickup_database as pickup_database
from acceptance.release_pickup_worker_peer import next_pass, worker
from acceptance.release_rollback_cli import rollback
from acceptance.release_session_peer import ReleaseSession, release_session, tool
from acceptance.seeds import seed_player
from acceptance.test_artificer_slot_e2e import FIELD, _craft_setup
from acceptance.test_release_snapshot import assert_edition, catalog_observations
from acceptance.test_training_catalog_cycle import authenticated_client
from content_release import build, write  # type: ignore[import-not-found]
from pack_files import scratch_pack
from redis.asyncio import Redis
from sample_fixtures import make_context

import db
import db_mutations
from dispatch_agent import DispatchAgent
from training_rules import load_training_activity_types

ABILITY = "mage_arcane_bolt"
PLAYER = "player_release_pickup"


async def item(client: httpx.AsyncClient, catalog: str, identity: str) -> dict:
    response = await client.get(f"/api/content/{catalog}")
    assert response.status_code == 200, response.text
    return next(row for row in response.json()["items"] if row["id"] == identity)


async def queue_craft(dsn: str, client: httpx.AsyncClient, player: str) -> str:
    async with asyncpg.create_pool(dsn, min_size=1, max_size=2) as pool:
        await _craft_setup(pool, player, "mage", location_id=FIELD)
        receipt = await client.post(
            "/api/activities", json={"type": "crafting", "parameters": {"recipe_id": "wooden_club"}}
        )
        assert receipt.status_code == 200, receipt.text
        activity_id = receipt.json()["activity_id"]
        await pool.execute(
            """UPDATE async_activities SET data=jsonb_set(data,'{resolve_at}','"2000-01-01T00:00:00+00:00"')
            WHERE id=$1""",
            activity_id,
        )
    return activity_id


async def crafting_cue(dsn: str, activity_id: str) -> str:
    conn = await asyncpg.connect(dsn)
    try:
        return await conn.fetchval(
            "SELECT data->'outcome'->'narrative_context'->>'recipe_cue' FROM async_activities WHERE id=$1",
            activity_id,
        )
    finally:
        await conn.close()


async def queue_training_completion(server: dict[str, str], poll: ReleaseSession) -> str:
    player = f"{PLAYER}_training"
    location = training_location()
    pool = await db.get_pool()
    await seed_player(pool, player_id=player, location_id=location)
    async with authenticated_client(server, player) as client:
        receipt = await client.post(
            "/api/activities",
            json={"type": "training", "parameters": {"program_id": "perception_drills"}},
        )
        assert receipt.status_code == 200, receipt.text
    activity_id = receipt.json()["activity_id"]
    due = "UPDATE training_activities SET transition_at = NOW() - INTERVAL '1 second' WHERE id = $1"
    await pool.execute(due, activity_id)
    assert "Copper Hollow" in (await next_pass(poll))["prompt"]
    await load_training_activity_types()
    call = game_tools(make_context(player, location_id=location).userdata, agent=DispatchAgent())
    decision = await call("resolve_activity", kind="training", id=activity_id, decision="fundamentals")
    assert decision["state"] == "running_second_half"
    await pool.execute(due, activity_id)
    return activity_id


async def test_operator_apply_reaches_http_poll_and_registered_sessions(
    operator: Operator,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    livekit_server: dict[str, str],
) -> None:
    content = scratch_pack(tmp_path, monkeypatch)
    monkeypatch.setenv("DATABASE_URL", operator.dsn)
    edition(content, "Copper Hollow", 8, 1)
    first = await operator.apply(content, "copper")
    logs: deque[str] = deque(maxlen=250)
    with closing(start_server(operator.dsn, log_tail=logs)) as server_context:
        server = next(server_context)
        async with (
            authenticated_client(server, PLAYER) as client,
            worker(operator, tmp_path) as poll,
            release_session(livekit_server, tmp_path, "copper", location="fixture_cave", preserve=True) as (
                a,
                session_a,
            ),
        ):
            copper = await poll.receive()
            assert "Copper Hollow" in copper["prompt"]
            assert "[FIXTURE_BRINDLE, divine]" in copper["exploration"]
            assert session_a["release_id"] == first
            started_a = await tool(a, "update_quest", quest_id="fixture_bell", new_stage_id=0)
            assert started_a["objective"] == "Find the bell at Copper Hollow."
            assert (await item(client, "archetypes", "mage"))["hp"]["base"] == 8
            try:
                training_id = await queue_training_completion(server, poll)
            finally:
                await db.close_all()
            edition(content, "Silver Hollow", 13, 2)
            change_training_bonus(content)
            change_divine_voice(content)
            second = await operator.apply(content, "silver")
            assert (await item(client, "archetypes", "mage"))["hp"]["base"] == 13
            assert (await item(client, "abilities", ABILITY))["cost"]["focus"] == 2
            activity_id = await queue_craft(operator.dsn, client, PLAYER)
            silver = await next_pass(poll)
            assert "Silver Hollow" in silver["prompt"]
            assert "[PICKUP_BRINDLE, divine]" in silver["exploration"]
            assert "[FIXTURE_BRINDLE, divine]" not in silver["exploration"]
            assert await crafting_cue(operator.dsn, activity_id) == "Silver Hollow crafting cue"
            assert poll.child.returncode is None
            os.kill(int(server["pid"]), 0)
            async with release_session(livekit_server, tmp_path, "silver", location="fixture_cave") as (b, session_b):
                assert session_b["release_id"] == second
                started_b = await tool(b, "update_quest", quest_id="fixture_bell", new_stage_id=0)
                assert started_b["objective"] == "Find the bell at Silver Hollow."
                assert_edition(await catalog_observations(a), "Copper Hollow", "Silver Hollow", 8, "standard")
                assert_edition(await catalog_observations(b), "Silver Hollow", "Copper Hollow", 13, "standard")
            await a.request("end")
            conn = await asyncpg.connect(operator.dsn)
            try:
                training = await conn.fetchrow(
                    "SELECT state, data->'micro_bonus'->>'counter_bonus' AS bonus FROM training_activities WHERE id=$1",
                    training_id,
                )
                assert training is not None and tuple(training) == ("complete", "3")
                summary = await conn.fetchrow(
                    "SELECT content_release_id, content_release_end_id FROM session_summaries WHERE session_id=$1",
                    session_a["session_id"],
                )
                assert summary is not None and tuple(summary) == (first, second)
            finally:
                await conn.close()


async def test_operator_plan_and_invalid_artifacts_leave_world_unchanged(
    operator: Operator,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    content = scratch_pack(tmp_path, monkeypatch)
    first = await operator.apply(content, "preview-baseline")
    edition(content, "Preview Hollow", 17, 2)
    artifact = tmp_path / "preview.json"
    release = build(content.parent, "preview")
    write(release, artifact)
    conn = await asyncpg.connect(operator.dsn)
    key = f"{operator.project}:item:wooden_club"
    async with Redis.from_url(os.environ["REDIS_URL"], decode_responses=True) as cache:
        await cache.set(key, "sentinel", ex=180)
        try:
            before = (
                await snapshot(conn),
                await conn.fetch("SELECT nspname FROM pg_namespace WHERE nspname LIKE 'content_r%' ORDER BY nspname"),
            )
            code, output = await operator.invoke(artifact, plan=True)
            assert code == 0, output
            assert release.version in output and release.hash in output
            assert catalog_lines(output)["recipes"]["wooden_club"] == "changed [name, narration_cues]"
            code, output = await operator.invoke(tmp_path / "missing.json")
            assert code != 0 and "artifact is missing" in output
            damaged = json.loads(artifact.read_text())
            damaged_recipe = next(row for row in damaged["catalogs"]["recipes.json"] if row["id"] == "wooden_club")
            damaged_recipe["name"] = "Changed without rebuilding"
            artifact.write_text(json.dumps(damaged))
            code, output = await operator.invoke(artifact)
            assert code != 0 and "content release hash mismatch" in output
            after = (
                await snapshot(conn),
                await conn.fetch("SELECT nspname FROM pg_namespace WHERE nspname LIKE 'content_r%' ORDER BY nspname"),
            )
            assert after == before
            assert await cache.get(key) == "sentinel"
        finally:
            await cache.delete(key)
            await conn.close()

    second = await operator.apply(content, "preview-current")
    monkeypatch.setenv("DATABASE_URL", operator.dsn)
    composed = tmp_path / "rollback.json"
    result = rollback(first, composed)
    assert result.returncode == 0, result.stderr
    code, output = await operator.invoke(composed, plan=True)
    assert code == 0 and "preview-baseline+rollback" in output
    assert catalog_lines(output)["recipes"]["wooden_club"] == "changed [name, narration_cues]"
    assert catalog_lines(output)["prompt_world"] == {"prompt_world": "changed [title]"}
    code, output = await operator.invoke(composed)
    assert code == 0, output
    code, output = await operator.invoke(composed)
    assert code != 0 and f"composed against content release {second}" in output


async def test_failed_candidate_keeps_old_catalogs_and_queries_then_recovers(
    operator: Operator,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    player = f"{PLAYER}_restore"
    content = scratch_pack(tmp_path, monkeypatch)
    edition(content, "Ash Hollow", 9, 1)
    first = await operator.apply(content, "ash")
    logs: deque[str] = deque(maxlen=250)
    with closing(start_server(operator.dsn, log_tail=logs)) as server_context:
        server = next(server_context)
        async with authenticated_client(server, player) as client, worker(operator, tmp_path) as poll:
            original = await poll.receive()
            assert "Ash Hollow" in original["prompt"]
            edition(content, "Broken Hollow", 14, 2)
            change_creation_race(content)
            broken = await operator.apply(content, "broken")
            conn = await asyncpg.connect(operator.dsn)
            try:
                schema = await conn.fetchval("SELECT public.content_release_schema($1)", broken)
                name = await conn.fetchval(
                    f"SELECT data->'name' FROM {schema}.archetype_abilities WHERE id=$1", ABILITY
                )
                await conn.execute(
                    f"UPDATE {schema}.archetype_abilities SET data=jsonb_set(data,'{{name}}','7') WHERE id=$1",
                    ABILITY,
                )
                assert (await item(client, "archetypes", "mage"))["hp"]["base"] == 9
                activity_id = await queue_craft(operator.dsn, client, player)
                assert await next_pass(poll) == original
                assert await crafting_cue(operator.dsn, activity_id) == "Ash Hollow crafting cue"
                for output in (list(logs), poll.log.read_text().splitlines()):
                    errors = [line for line in output if "refresh failed" in line]
                    assert errors, output
                    assert all(
                        f"{broken}" in line and f"archetype_abilities.json: {ABILITY}: /name" in line for line in errors
                    )
                assert await conn.fetchval("SELECT array_agg(id ORDER BY id) FROM public.live_content_releases()") == [
                    first
                ]

                unserved = f"{player}_paused"
                async with authenticated_client(server, unserved) as blocked:
                    waiting_id = await queue_craft(operator.dsn, blocked, unserved)
                previous_schema = await conn.fetchval("SELECT public.content_release_schema($1)", first)
                await conn.execute(f"DELETE FROM {previous_schema}.creation_offer WHERE id='creation_offer'")
                completed_passes = poll.log.read_text().count("Polling pass complete")
                assert (await next_pass(poll))["default_race"] is None
                assert poll.log.read_text().count("Polling pass complete") == completed_passes
                assert (
                    f"could not restore release {first}: Content preflight failed: creation_offer.json"
                    in poll.log.read_text()
                )
                assert (
                    await conn.fetchval(
                        "SELECT data->>'status' FROM async_activities WHERE id=$1",
                        waiting_id,
                    )
                    == "in_progress"
                )

                await conn.execute(
                    f"UPDATE {schema}.archetype_abilities SET data=jsonb_set(data,'{{name}}',$2::jsonb) WHERE id=$1",
                    ABILITY,
                    name,
                )
                assert (await item(client, "archetypes", "mage"))["hp"]["base"] == 14
                repaired = await next_pass(poll)
                assert "Broken Hollow" in repaired["prompt"] and repaired["default_race"] == "korath"
                assert await crafting_cue(operator.dsn, waiting_id) == "Broken Hollow crafting cue"
                edition(content, "Gold Hollow", 16, 3)
                await operator.apply(content, "gold")
                assert (await item(client, "archetypes", "mage"))["hp"]["base"] == 16
                assert "Gold Hollow" in (await next_pass(poll))["prompt"]
            finally:
                await conn.close()


async def wait_for_table_read(conn: asyncpg.Connection, relation: str, *, readers: int = 1) -> None:
    async with asyncio.timeout(12):
        while True:
            count = await conn.fetchval(
                "SELECT count(*) FROM pg_locks WHERE relation=$1::regclass AND mode='AccessShareLock' AND NOT granted",
                relation,
            )
            assert isinstance(count, int)
            if count >= readers:
                return
            await asyncio.sleep(0.02)


async def test_concurrent_reload_and_second_apply_keep_complete_editions(
    operator: Operator,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    content = scratch_pack(tmp_path, monkeypatch)
    edition(content, "Old Hollow", 10, 1)
    await operator.apply(content, "old")
    logs: deque[str] = deque(maxlen=250)
    with closing(start_server(operator.dsn, log_tail=logs)) as server_context:
        player = f"{PLAYER}_concurrent"
        async with (
            authenticated_client(next(server_context), player) as client,
            worker(operator, tmp_path) as poll,
        ):
            client.timeout = httpx.Timeout(50)
            assert "Old Hollow" in (await poll.receive())["prompt"]
            activity_id = await queue_craft(operator.dsn, client, player)
            edition(content, "Middle Hollow", 15, 2)
            middle = await operator.apply(content, "middle")
            conn = await asyncpg.connect(operator.dsn)
            burst = []
            polling = None
            try:
                schema = await conn.fetchval("SELECT public.content_release_schema($1)", middle)
                relation = f"{schema}.archetype_abilities"
                async with conn.transaction():
                    await conn.execute(f"LOCK TABLE {relation} IN ACCESS EXCLUSIVE MODE")
                    burst = [asyncio.create_task(item(client, "abilities", ABILITY)) for _ in range(4)]
                    polling = asyncio.create_task(next_pass(poll))
                    await wait_for_table_read(conn, relation, readers=2)
                    async with asyncio.timeout(8):
                        while sum("/api/content/abilities" in line for line in list(logs)) < len(burst):
                            await asyncio.sleep(0.02)
                    edition(content, "New Hollow", 19, 3)
                    await operator.apply(content, "new")
                assert [row["cost"]["focus"] for row in await asyncio.gather(*burst)] == [2] * len(burst)
                assert (
                    sum(
                        line.startswith("Loaded ") and line.endswith(" archetypes") and " role " not in line
                        for line in list(logs)
                    )
                    == 2
                )
                assert "Middle Hollow" in (await polling)["prompt"]
                assert await crafting_cue(operator.dsn, activity_id) == "Middle Hollow crafting cue"
                assert "New Hollow" in (await next_pass(poll))["prompt"]
                assert (await item(client, "abilities", ABILITY))["cost"]["focus"] == 3
                assert (await item(client, "archetypes", "mage"))["hp"]["base"] == 19
            finally:
                await asyncio.gather(*burst, return_exceptions=True)
                if polling is not None:
                    await asyncio.gather(polling, return_exceptions=True)
                await conn.close()


async def test_waiting_inventory_request_keeps_its_postgres_snapshot(
    operator: Operator,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    content = scratch_pack(tmp_path, monkeypatch)
    edition(content, "Waiting Hollow", 10, 1)
    template_edition(content, "Waiting Hollow", 3600, missile_tier="minor")
    player = f"{PLAYER}_waiting"
    async with asyncpg.create_pool(operator.dsn, min_size=1, max_size=2) as pool:
        await pool.execute("SELECT setval(pg_get_serial_sequence('public.content_releases', 'id'), 99, false)")
        initial = await operator.apply(content, "waiting")
        assert initial == 99
        await seed_player(pool, player_id=player, class_="mage", location_id=FIELD)
        await db_mutations.add_inventory_item(player, "spear_common", 1, tainted=False, conn=pool)

    async def inventory_name(client: httpx.AsyncClient) -> str:
        response = await client.get("/api/inventory")
        assert response.status_code == 200, response.text
        return next(row["name"] for row in response.json()["inventory"] if row["id"] == "spear_common")

    async def templates(client: httpx.AsyncClient) -> tuple[str, str, str, bool]:
        response = await client.get("/api/activity-templates")
        assert response.status_code == 200, response.text
        items = {row["id"]: row for group in response.json()["groups"] for row in group["items"]}
        study = items["arcane_study"]
        return (
            items["wooden_club"]["name"],
            study["name"],
            study["duration"],
            "arcane_magic_missile" in study["params"]["studiable_spell_ids"],
        )

    logs: deque[str] = deque(maxlen=250)
    with closing(start_server(operator.dsn, log_tail=logs)) as server_context:
        async with authenticated_client(next(server_context), player) as client:
            client.timeout = httpx.Timeout(40)
            conn = await asyncpg.connect(operator.dsn)
            pending = None
            pending_templates = None
            try:
                schema = await conn.fetchval("SELECT public.content_release_schema($1)", initial)
                relation = f"{schema}.items"
                async with conn.transaction():
                    await conn.execute(f"LOCK TABLE {relation} IN ACCESS EXCLUSIVE MODE")
                    pending = asyncio.create_task(inventory_name(client))
                    await wait_for_table_read(conn, relation)
                    edition(content, "Active Hollow", 19, 2)
                    template_edition(content, "Active Hollow", 7200, missile_tier="standard")
                    active = await operator.apply(content, "active")
                    assert active == 100
                    assert (await item(client, "archetypes", "mage"))["hp"]["base"] == 19, "\n".join(logs)
                    assert await conn.fetchval(
                        "SELECT array_agg(id ORDER BY id) FROM public.live_content_releases()"
                    ) == [
                        initial,
                        active,
                    ]
                assert await pending == "Spear of Waiting Hollow"
                assert await inventory_name(client) == "Spear of Active Hollow"
                assert await conn.fetchval("SELECT array_agg(id ORDER BY id) FROM public.live_content_releases()") == [
                    active
                ]
                async with conn.transaction():
                    await conn.execute("LOCK TABLE public.character_spells IN ACCESS EXCLUSIVE MODE")
                    pending_templates = asyncio.create_task(templates(client))
                    await wait_for_table_read(conn, "public.character_spells")
                    edition(content, "Next Hollow", 21, 2)
                    template_edition(content, "Next Hollow", 10800, missile_tier="minor")
                    await operator.apply(content, "next")
                    assert (await item(client, "archetypes", "mage"))["hp"]["base"] == 21, "\n".join(logs)
                assert await pending_templates == ("Active Hollow club", "Active Hollow study", "4h", False)
                assert await templates(client) == ("Next Hollow club", "Next Hollow study", "6h", True)
            finally:
                if pending is not None:
                    await asyncio.gather(pending, return_exceptions=True)
                if pending_templates is not None:
                    await asyncio.gather(pending_templates, return_exceptions=True)
                await conn.close()


async def test_waiting_worker_pass_keeps_its_postgres_snapshot(
    operator: Operator,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    content = scratch_pack(tmp_path, monkeypatch)
    edition(content, "Paused Hollow", 10, 1)
    await operator.apply(content, "paused")
    player = f"{PLAYER}_paused"
    with closing(start_server(operator.dsn)) as server_context:
        async with authenticated_client(next(server_context), player) as client, worker(operator, tmp_path) as poll:
            assert "Paused Hollow" in (await poll.receive())["prompt"]
            activity_id = await queue_craft(operator.dsn, client, player)
            assert await next_pass(poll, "observe") == {"phase": "narration"}
            edition(content, "Resumed Hollow", 19, 2)
            await operator.apply(content, "resumed")
            resumed = await next_pass(poll, "resume")
            assert resumed["item"] == "Spear of Paused Hollow"
            assert await crafting_cue(operator.dsn, activity_id) == "Paused Hollow crafting cue"
            assert "Resumed Hollow" in (await next_pass(poll))["prompt"]
