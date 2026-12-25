"""Release publication and session admission against real PostgreSQL and Valkey."""

import asyncio
import hashlib
import json
from contextlib import closing
from pathlib import Path

import asyncpg
import pytest
from acceptance._seed_snapshot import default_mode as default_mode
from acceptance._seed_snapshot import release_history, seed_content
from acceptance._server import start_server
from acceptance.content_plan_state import read_catalog
from acceptance.release_session_peer import ReleaseSession, release_session, tool
from acceptance.release_snapshot_fixtures import apply, playback_bytes, replace_fixture_loop, replace_row
from acceptance.release_snapshot_fixtures import authored_release as authored_release
from acceptance.test_content_release import edit_location
from acceptance.test_training_catalog_cycle import authenticated_client

import db
from db_content_queries import get_location
from session_versions import capture


async def test_pinned_reads_survive_reset_and_cache_expiration(fresh_migrated_db: str, authored_release: Path) -> None:
    location_id = edit_location(authored_release, "A bell sounds across the inlet.")
    first = await apply(fresh_migrated_db)
    assert (await capture()).content_release_id == first
    initial = await get_location(location_id)
    assert initial is not None and initial["description"] == "A bell sounds across the inlet."

    edit_location(authored_release, "A forge rings across the inlet.")
    second = await apply(fresh_migrated_db)
    assert second != first
    assert (await capture()).content_release_id == first

    pool = await db.get_pool()
    async with pool.acquire() as conn:
        backend = conn.get_server_pid()
    admin = await asyncpg.connect(fresh_migrated_db)
    try:
        assert await admin.fetchval("SELECT pg_terminate_backend($1, 5000)", backend)
    finally:
        await admin.close()

    redis = await db.get_redis()
    key = db.content_cache_key(f"location:{location_id}")
    assert await redis.pexpire(key, 1)
    async with asyncio.timeout(5):
        while await redis.exists(key):
            await asyncio.sleep(0.01)
    assert await get_location(location_id) == initial
    async with pool.acquire() as conn:
        assert conn.get_server_pid() != backend
        assert (
            await conn.fetchval("SELECT data->>'description' FROM locations WHERE id=$1", location_id)
            == initial["description"]
        )

    await db.close_all()
    assert (await capture()).content_release_id == second
    updated = await get_location(location_id)
    assert updated is not None and updated["description"] == "A forge rings across the inlet."
    cached = await (await db.get_redis()).get(key)
    assert cached is not None and json.loads(cached) == initial


@pytest.mark.parametrize("entry", ["session", "agent", "production-worker", "development-worker", "server"])
async def test_receipt_without_snapshot_refuses_startup(
    fresh_migrated_db: str,
    authored_release: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    entry: str,
) -> None:
    release_id = await apply(fresh_migrated_db)
    conn = await asyncpg.connect(fresh_migrated_db)
    try:
        schema = await conn.fetchval("SELECT public.content_release_schema($1)", release_id)
        await conn.execute(f"DROP SCHEMA {schema} CASCADE")
    finally:
        await conn.close()

    async def unexpected_poll() -> None:
        pytest.fail("Worker poll began despite the missing snapshot")

    if entry.endswith("worker"):
        import async_worker

        monkeypatch.setattr(async_worker, "resolve_due_activities", unexpected_poll)
    diagnostic = f"Content release {release_id} has no snapshot. Run bun run seed"
    if entry == "session":
        from livekit.agents.testing import fake_job_context
        from livekit.rtc import Room

        import agent

        with (
            fake_job_context(room=Room(), job_metadata='{"player_id": "refused-player"}') as ctx,
            pytest.raises(asyncpg.InvalidSchemaNameError, match=diagnostic),
        ):
            await agent.dm_session(ctx)
        return

    for key, value in {
        "AGENT_ENV": "production" if entry != "development-worker" else "development",
        "SERVER_URL": "http://localhost:3000",
        "INTERNAL_SECRET": "snapshot-test",
        "ANTHROPIC_API_KEY": "snapshot-test",
        "INWORLD_API_KEY": "snapshot-test",
        "MEDIA_DIR": str(tmp_path),
    }.items():
        monkeypatch.setenv(key, value)
    if entry == "server":
        output = await refused_server()
        assert diagnostic in output
    elif entry == "development-worker":
        from async_worker import main

        with pytest.raises(asyncpg.InvalidSchemaNameError, match=diagnostic):
            await main()
    else:
        from async_worker import main
        from production_preflight import production_preflight

        with pytest.raises(SystemExit) as exc:
            if entry == "agent":
                await production_preflight("agent")
            else:
                await main()
        assert exc.value.code == 1
        assert diagnostic in caplog.text


ROOT = Path(__file__).resolve().parents[4]


async def refused_server() -> str:
    import os

    child = await asyncio.create_subprocess_exec(
        "bun",
        "--no-env-file",
        "apps/server/src/index.ts",
        cwd=ROOT,
        env={**os.environ, "NODE_ENV": "development", "PORT": "0"},
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    try:
        output, _ = await asyncio.wait_for(child.communicate(), 15)
    except TimeoutError:
        pytest.fail("Server kept running despite the missing snapshot")
    finally:
        if child.returncode is None:
            child.kill()
            await child.wait()
    assert child.returncode != 0, output.decode()
    return output.decode()


def catalog_edition(content: Path, title: str, *, hp: int, reward: int, durability: str) -> None:
    replace_row(content, "locations", "fixture_cave", description=f"The bell echoes over {title}.")
    replace_row(content, "events", "fixture_bell_event", description=f"The bell sounds once in {title}.")
    replace_row(
        content,
        "npcs",
        "fixture_guide",
        knowledge={"free": [f"Listen for {title}."], "disposition >= friendly": [], "disposition >= trusted": []},
    )
    replace_row(content, "items", "spear_common", name=f"Spear of {title}", durability_tier=durability)
    replace_row(content, "encounter_templates", "shade_cluster", difficulty="easy" if hp == 8 else "moderate")
    creature = next(row for row in json.loads((content / "creatures.json").read_text()) if row["id"] == "hollow_shade")
    replace_row(
        content,
        "creatures",
        "hollow_shade",
        hp=hp,
        narration={**creature["narration"], "first_sighting": f"Scraping near {title}."},
    )
    quest = next(row for row in json.loads((content / "quests.json").read_text()) if row["id"] == "fixture_bell")
    stage = quest["stages"][0]
    stage["objective"] = f"Find the bell at {title}."
    stage["on_complete"]["rewards"] = [{"item_id": "spear_common", "quantity": reward}]
    replace_row(content, "quests", "fixture_bell", stages=quest["stages"])


async def catalog_observations(peer: ReleaseSession) -> tuple:
    here = await tool(peer, "query_info", kind="location", target_id="fixture_cave")
    npc = await tool(peer, "query_info", kind="npc", target_id="fixture_guide")
    pack = await tool(peer, "query_info", kind="inventory")
    spear = next(item for item in pack["items"] if item["id"] == "spear_common")
    bestiary = await tool(peer, "query_info", kind="creature")
    encounter = next(row for row in bestiary["encounter_templates"] if row["id"] == "shade_cluster")
    creature = await tool(peer, "query_info", kind="creature", target_id="hollow_shade")
    warm = await peer.request("warm")
    return here["description"], npc["knowledge"], spear, encounter, creature["hp"], warm


def assert_edition(observed: tuple, title: str, opposite: str, hp: int, durability: str) -> None:
    location, knowledge, item, encounter, creature_hp, warm = observed
    assert location == f"The bell echoes over {title}."
    assert knowledge == [f"Listen for {title}."]
    assert item["name"] == f"Spear of {title}" and item["durability_tier"] == durability
    assert encounter["description"] == f"Scraping near {title}."
    assert encounter["difficulty"] == ("easy" if hp == 8 else "moderate")
    assert creature_hp == hp
    assert f"Find the bell at {title}." in warm
    assert opposite not in json.dumps(observed)


async def test_live_sessions_observe_their_own_catalogs_and_keep_writing(
    fresh_migrated_db: str,
    authored_release: Path,
    livekit_server: dict[str, str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    art = read_catalog(authored_release, "location_art")[0]
    prefix = "https://media.example.invalid/assets/v1"
    monkeypatch.setenv("MEDIA_BASE_URL", prefix)
    catalog_edition(authored_release, "Copper Hollow", hp=8, reward=2, durability="standard")
    first = await apply(fresh_migrated_db)
    async with release_session(livekit_server, tmp_path, "copper", location="fixture_quay", preserve=True) as (
        a,
        session_a,
    ):
        assert session_a["release_id"] == first
        start = await tool(a, "update_quest", quest_id="fixture_bell", new_stage_id=0)
        assert start["objective"] == "Find the bell at Copper Hollow."
        assert_edition(await catalog_observations(a), "Copper Hollow", "Silver Hollow", 8, "standard")

        alternate = (ROOT / "apps/mobile/assets/images/locations/loading_abstract.png").read_bytes()
        (authored_release.parent / art["asset"]).write_bytes(alternate)
        replacement = hashlib.sha256(alternate).hexdigest()
        assert replacement != art["sha256"]
        replace_row(authored_release, "location_art", art["id"], sha256=replacement, size_bytes=len(alternate))
        catalog_edition(authored_release, "Silver Hollow", hp=13, reward=3, durability="reinforced")
        second = await apply(fresh_migrated_db)
        public_location = await get_location("fixture_cave")
        assert public_location is not None and public_location["description"] == "The bell echoes over Silver Hollow."
        async with release_session(livekit_server, tmp_path, "silver", location="fixture_quay") as (b, session_b):
            assert session_b["release_id"] == second
            start = await tool(b, "update_quest", quest_id="fixture_bell", new_stage_id=0)
            assert start["objective"] == "Find the bell at Silver Hollow."
            assert_edition(await catalog_observations(b), "Silver Hollow", "Copper Hollow", 13, "reinforced")
            assert_edition(await catalog_observations(a), "Copper Hollow", "Silver Hollow", 8, "standard")
            await tool(b, "move_player", destination_id="fixture_path")
            arrival = await tool(b, "move_player", destination_id="fixture_cave")
            assert json.dumps(arrival).count("The bell sounds once in Silver Hollow.") == 1

            with closing(start_server(fresh_migrated_db)) as listening:
                server = next(listening)
                for session, digest in ((session_a, art["sha256"]), (session_b, replacement)):
                    async with authenticated_client(server, session["player_id"]) as client:
                        response = await client.get("/api/media", params={"release_id": session["release_id"]})
                    assert response.status_code == 200, response.text
                    manifest = response.json()
                    assert manifest["release_id"] == str(session["release_id"])
                    picture = next(row for row in manifest["media"] if row["id"] == art["id"])
                    assert picture["sha256"] == digest and picture["url"] == f"{prefix}/{digest}.png"

            admin = await asyncpg.connect(fresh_migrated_db)
            try:
                assert await admin.fetchval("SELECT count(*) FROM public.local_release_media") == 0
            finally:
                await admin.close()

            redis = await db.get_redis()
            keys_a = await a.request("keys")
            keys_b = await b.request("keys")
            assert set(keys_a).isdisjoint(keys_b)
            assert await redis.exists(*keys_a, *keys_b) == len(keys_a) + len(keys_b)
            assert await asyncio.gather(*(redis.pexpire(key, 1) for key in keys_a)) == [True] * len(keys_a)
            async with asyncio.timeout(5):
                while await redis.exists(*keys_a):
                    await asyncio.sleep(0.01)
            assert await a.request("reconnect") == first
            assert_edition(await catalog_observations(a), "Copper Hollow", "Silver Hollow", 8, "standard")

        await tool(a, "move_player", destination_id="fixture_path")
        arrival = await tool(a, "move_player", destination_id="fixture_cave")
        assert json.dumps(arrival).count("The bell sounds once in Copper Hollow.") == 1
        (progress,) = arrival["quest_updates"]
        assert {"type": "item", "item_id": "spear_common", "quantity": 2} in progress["rewards_applied"]
        await a.request("end")
        admin = await asyncpg.connect(fresh_migrated_db)
        try:
            player_id = session_a["player_id"]
            assert (
                await admin.fetchval(
                    "SELECT (data->>'quantity')::int FROM player_inventory WHERE player_id=$1 AND item_id='spear_common'",
                    player_id,
                )
                == 3
            )
            assert (
                await admin.fetchval(
                    "SELECT data->>'stage_id' FROM player_quests WHERE player_id=$1 AND quest_id='fixture_bell'",
                    player_id,
                )
                == "fixture_clear_bell"
            )
            summary = await admin.fetchrow(
                "SELECT content_release_id, content_release_end_id FROM session_summaries WHERE session_id=$1",
                session_a["session_id"],
            )
            assert tuple(summary) == (first, second)
        finally:
            await admin.close()

    async with release_session(
        livekit_server, tmp_path, "copper-resumed", location="fixture_cave", player_id=session_a["player_id"]
    ) as (resumed, resumed_session):
        assert resumed_session["release_id"] == second
        assert await resumed.request("authored-cues") == []


@pytest.mark.parametrize("removed", ["stage", "decision", "option"])
async def test_destructive_quest_edit_waits_for_live_session(
    fresh_migrated_db: str,
    authored_release: Path,
    livekit_server: dict[str, str],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    removed: str,
) -> None:
    first = await apply(fresh_migrated_db)
    path = authored_release / "quests.json"
    quest = next(row for row in json.loads(path.read_text()) if row["id"] == "fixture_bell")
    stages = quest["stages"]
    if removed == "stage":
        stage = stages.pop(1)["id"]
        replace_row(authored_release, "events", "fixture_bell_event", held="The bell stage is removed in this release.")
        del quest["global_hints"][stage]
        quest["scene_graph"][0]["stage_refs"] = [0, 1]
        traveler = next(
            row for row in json.loads((authored_release / "npcs.json").read_text()) if row["id"] == "fixture_umi"
        )
        itinerary = traveler["itinerary"]
        itinerary["rumors"] = [rumor for rumor in itinerary["rumors"] if rumor["stage_id"] != stage]
        replace_row(authored_release, "npcs", traveler["id"], itinerary=itinerary)
        expected = stage
    elif removed == "decision":
        stages[2]["completion_conditions"]["decision"] = "fixture_new_bell_choice"
        expected = "fixture_bell_choice=fixture_ring"
    else:
        del stages[2]["completion_conditions"]["options"]["fixture_ring"]
        expected = "fixture_bell_choice=fixture_ring"
    replace_row(
        authored_release, "quests", "fixture_bell", **{key: value for key, value in quest.items() if key != "id"}
    )

    async with release_session(livekit_server, tmp_path, "quest", location="fixture_quay", preserve=True) as (
        a,
        session,
    ):
        published = await tool(a, "update_quest", quest_id="fixture_bell", new_stage_id=0)
        assert published["objective"] == "Reach Bell Cave."
        player = session["player_id"]
        before = await release_history(fresh_migrated_db)
        admin = await asyncpg.connect(fresh_migrated_db)
        try:
            catalog_sql = "SELECT data FROM quests WHERE id='fixture_bell'"
            schema_sql = "SELECT nspname FROM pg_namespace WHERE nspname LIKE 'content_r%' ORDER BY nspname"
            authored = await admin.fetchval(catalog_sql)
            schemas = await admin.fetch(schema_sql)
            capsys.readouterr()
            with pytest.raises(SystemExit) as refusal:
                await seed_content.main()
            assert refusal.value.code == 1
            assert f"quest fixture_bell in content release {first} still has a live DM session" in (
                diagnostic := capsys.readouterr().out
            )
            assert expected in diagnostic
            assert await release_history(fresh_migrated_db) == before
            assert await admin.fetchval(catalog_sql) == authored
            assert await admin.fetch(schema_sql) == schemas
        finally:
            await admin.close()

    worker = await db.open_content_handle(first)
    try:
        second = await apply(fresh_migrated_db)
        assert worker.release_id == first
    finally:
        await worker.close()
    async with release_session(livekit_server, tmp_path, "resume", location="fixture_quay", player_id=player) as (
        b,
        session,
    ):
        assert session["release_id"] == second
        assert "Reach Bell Cave." in await b.request("warm")


async def test_host_and_guest_hydrate_the_session_release_projection(
    fresh_migrated_db: str,
    authored_release: Path,
    livekit_server: dict[str, str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from datetime import UTC, datetime
    from uuid import uuid4

    import db_mutations
    from creation_rules import build_character_data

    monkeypatch.delenv("SEED_PRODUCTION", raising=False)
    monkeypatch.delenv("MEDIA_BASE_URL", raising=False)
    first = await apply(fresh_migrated_db)
    guest = f"projection-{uuid4().hex}"
    sheet = build_character_data("Vale", "human", "mage", "kaelen", "", created_at=datetime.now(UTC))
    sheet.update(level=3, location_id="fixture_cave", session_count=7)
    await db_mutations.create_player(guest, None, sheet)
    await db_mutations.set_player_flag(guest, "onboarding_beat", 4)

    async def tiers() -> list[str]:
        stored = await (await db.get_pool()).fetchval(
            "SELECT data->'unlocked_spell_tiers' FROM players WHERE player_id=$1", guest
        )
        return json.loads(stored)

    assert "standard" in await tiers()
    async with release_session(livekit_server, tmp_path, "original", location="fixture_cave") as (a, session):
        assert session["release_id"] == first
        assert session["init"]["release_id"] == str(first)
        mage = next(
            row for row in json.loads((authored_release / "archetypes.json").read_text()) if row["id"] == "mage"
        )
        replace_row(
            authored_release,
            "archetypes",
            "mage",
            spell_tier_min_levels={**mage["spell_tier_min_levels"], "standard": 4},
        )
        path = authored_release / "items.json"
        items = json.loads(path.read_text())
        template = next(row for row in items if row["id"] == "spear_common")
        items.append({**template, "id": "silver_release_spear", "name": "Silver Release Spear"})
        path.write_text(json.dumps(items))
        original, changed = replace_fixture_loop(authored_release)
        second = await apply(fresh_migrated_db)
        assert "standard" not in await tiers()
        await db_mutations.add_inventory_item(guest, "silver_release_spear", 1, tainted=False)

        packet = await a.request("guest", player_id=guest)
        assert packet["character"]["player_id"] == guest
        assert packet["release_id"] == str(first)
        assert packet["soundscape_beds"]["dungeon_ancient_hum"] == "wind_ruins"
        assert any(
            item["id"] == "silver_release_spear" and item["name"] == "Silver Release Spear"
            for item in packet["inventory"]
        )
        assert "standard" in await tiers()

        host = session["player_id"]
        await db_mutations.add_inventory_item(host, "silver_release_spear", 1, tainted=False)
        for item_id in ("silver_release_spear", "spear_common"):
            await tool(a, "transact", item_id=item_id, delta=0, source="pack", action="equip")
        held = await (await db.get_pool()).fetch(
            "SELECT item_id, data FROM player_inventory WHERE player_id=$1 AND item_id = ANY($2)",
            host,
            ["silver_release_spear", "spear_common"],
        )
        gear = {row["item_id"]: json.loads(row["data"]) for row in held}
        assert {item_id: (row["quantity"], row.get("equipped")) for item_id, row in gear.items()} == {
            "silver_release_spear": (1, False),
            "spear_common": (1, True),
        }
        reconnected = await a.request("reconnect-init")
        assert reconnected["character"]["player_id"] == host
        assert reconnected["release_id"] == str(first)
        with closing(start_server(fresh_migrated_db)) as listening:
            server = next(listening)
            assert await playback_bytes(server, packet) == original
            assert await playback_bytes(server, reconnected) == original

    async with release_session(livekit_server, tmp_path, "new-host", location="fixture_cave", player_id=guest) as (
        _,
        session,
    ):
        assert session["release_id"] == second
        assert session["init"]["release_id"] == str(second)
        with closing(start_server(fresh_migrated_db)) as listening:
            server = next(listening)
            assert await playback_bytes(server, session["init"]) == changed
            assert await playback_bytes(server, {**session["init"], "release_id": "9223372036854775807"}) is None
        assert "standard" not in await tiers()


async def test_scene_offer_and_bound_event_follow_the_pinned_release(fresh_migrated_db, authored_release):
    from catalog_fixtures import load_runtime_catalog_fixtures

    import event_rows

    scene_id = "fixture_lookout_scene"
    encounter = "hollowed_scout"
    watch = "fixture_watch"
    first = await apply(fresh_migrated_db)
    try:
        assert (await capture()).content_release_id == first
        await event_rows.load_event_rows()
        (original,) = event_rows.candidates("phase_resolved", watch, encounter)
        alternate = "Two boots drag slowly over the flagstones."
        replace_row(authored_release, "scenes", scene_id, residue=alternate)
        second = await apply(fresh_migrated_db)
        assert second != first

        await event_rows.load_event_rows()
        assert event_rows.candidates("phase_resolved", watch, encounter) == [original]
        await db.close_all()
        assert (await capture()).content_release_id == second
        await event_rows.load_event_rows()
        (updated,) = event_rows.candidates("phase_resolved", watch, encounter)
        assert updated["scene"]["residue"] == alternate
        assert original["scene"]["residue"] != alternate
    finally:
        load_runtime_catalog_fixtures()
