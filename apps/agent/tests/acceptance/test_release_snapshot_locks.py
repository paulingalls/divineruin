"""Session admission, recovery and snapshot lifetime against PostgreSQL locks."""

import asyncio
import json
from pathlib import Path

import asyncpg
import pytest
from acceptance._seed_snapshot import default_mode as default_mode
from acceptance.release_snapshot_fixtures import apply, replace_row
from acceptance.release_snapshot_fixtures import authored_release as authored_release
from acceptance.test_content_release import edit_location

import db
from advisory_locks import CONTENT_RELEASE_LOCK_CLASS
from db_content_queries import get_location
from release_pin import DM_RELEASE_LEASE
from session_versions import capture


async def wait_for_release_gate(admin: asyncpg.Connection) -> None:
    async with asyncio.timeout(8):
        while not await admin.fetchval(
            """
            SELECT EXISTS (
                SELECT 1 FROM pg_locks
                WHERE locktype='advisory' AND NOT granted
                  AND database=(SELECT oid FROM pg_database WHERE datname=current_database())
                  AND objsubid=2 AND classid=$1::bigint::oid AND objid=0
            )
            """,
            CONTENT_RELEASE_LOCK_CLASS,
        ):
            await asyncio.sleep(0.02)


@pytest.mark.parametrize("apply_first", [False, True], ids=["startup-first", "apply-first"])
async def test_session_capture_and_apply_share_the_gate(
    fresh_migrated_db: str, authored_release: Path, monkeypatch: pytest.MonkeyPatch, apply_first: bool
) -> None:
    import release_snapshot  # type: ignore[import-not-found]

    location = edit_location(authored_release, "A sounds")
    first = await apply(fresh_migrated_db)
    edit_location(authored_release, "B sounds")
    entered, resume = asyncio.Event(), asyncio.Event()
    owner = release_snapshot if apply_first else db
    method = "record" if apply_first else "take_snapshot"
    original = getattr(owner, method)

    async def pause(*args):
        entered.set()
        await resume.wait()
        return await original(*args)

    monkeypatch.setattr(owner, method, pause)
    admin = await asyncpg.connect(fresh_migrated_db)
    try:
        async with asyncio.TaskGroup() as group:
            if apply_first:
                publish = group.create_task(apply(fresh_migrated_db))
            else:
                startup = group.create_task(capture())
            await asyncio.wait_for(entered.wait(), 8)
            if apply_first:
                startup = group.create_task(capture())
            else:
                publish = group.create_task(apply(fresh_migrated_db))
            await wait_for_release_gate(admin)
            resume.set()
        pinned, newest = startup.result().content_release_id, publish.result()
        assert pinned == (newest if apply_first else first)
        assert await admin.fetchval("SELECT public.require_content_snapshot($1)", pinned)
        observed = await get_location(location)
        assert observed is not None and observed["description"] == ("B sounds" if apply_first else "A sounds")
    finally:
        await admin.close()


async def test_supersession_age_and_recovered_lease_control_retirement(
    fresh_migrated_db: str, authored_release: Path
) -> None:
    from session_cap import SESSION_CAP_SECONDS

    location = edit_location(authored_release, "A bell still ringing")
    first = await apply(fresh_migrated_db)
    admin = await asyncpg.connect(fresh_migrated_db)
    try:
        first_schema = await admin.fetchval("SELECT public.content_release_schema($1)", first)
        await admin.execute(
            "UPDATE content_releases SET applied_at = clock_timestamp() - make_interval(secs => $2) WHERE id=$1",
            first,
            SESSION_CAP_SECONDS + 1,
        )
        held = await apply(fresh_migrated_db)
        assert await admin.fetchval("SELECT to_regnamespace($1) IS NOT NULL", first_schema)
        held_schema = await admin.fetchval("SELECT public.content_release_schema($1)", held)
        assert (await capture()).content_release_id == held
        second = await apply(fresh_migrated_db)

        lease_pid = await admin.fetchval(
            """
            SELECT locks.pid
            FROM pg_locks AS locks JOIN pg_stat_activity AS activity USING (pid)
            WHERE activity.datname=current_database() AND locks.locktype='advisory'
              AND locks.objsubid=2 AND locks.objid=$1::bigint::oid AND locks.mode='ShareLock'
            """,
            held,
        )
        assert await admin.fetchval("SELECT pg_terminate_backend($1, 5000)", lease_pid)
        async with asyncio.timeout(8):
            while not await admin.fetchval(
                "SELECT EXISTS(SELECT 1 FROM public.live_content_releases() WHERE id=$1)", held
            ):
                await asyncio.sleep(0.02)
        await admin.execute(
            "UPDATE content_releases SET applied_at = clock_timestamp() - make_interval(secs => $2) WHERE id=$1",
            second,
            SESSION_CAP_SECONDS + 1,
        )
        edit_location(authored_release, "A different bell")
        await apply(fresh_migrated_db)
        assert await admin.fetchval("SELECT to_regnamespace($1) IS NOT NULL", held_schema)
        still_a = await get_location(location)
        assert still_a is not None and still_a["description"] == "A bell still ringing"

        await db.close_all()
        await apply(fresh_migrated_db)
        assert not await admin.fetchval("SELECT to_regnamespace($1) IS NOT NULL", held_schema)
        assert await admin.fetchval("SELECT catalogs IS NOT NULL FROM content_releases WHERE id=$1", held)
    finally:
        await admin.close()


async def test_two_applies_each_publish_a_coherent_snapshot(
    fresh_migrated_db: str, authored_release: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import release_snapshot  # type: ignore[import-not-found]
    from acceptance._seed_snapshot import release_history, seed_content

    location = edit_location(authored_release, "First apply")
    entered, resume = asyncio.Event(), asyncio.Event()
    original = release_snapshot.record

    async def pause_first(*args):
        if not entered.is_set():
            entered.set()
            await resume.wait()
        return await original(*args)

    monkeypatch.setattr(release_snapshot, "record", pause_first)
    admin = await asyncpg.connect(fresh_migrated_db)
    try:
        async with asyncio.TaskGroup() as group:
            group.create_task(seed_content.main())
            await asyncio.wait_for(entered.wait(), 8)
            edit_location(authored_release, "Second apply")
            group.create_task(seed_content.main())
            await wait_for_release_gate(admin)
            resume.set()
        first, second = await release_history(fresh_migrated_db)
        for row, expected in [(first, "First apply"), (second, "Second apply")]:
            schema = await admin.fetchval("SELECT public.require_content_snapshot($1)", row["id"])
            stored = await admin.fetchval(f"SELECT data->>'description' FROM {schema}.locations WHERE id=$1", location)
            assert stored == expected
    finally:
        await admin.close()


async def test_another_databases_lease_does_not_protect_this_release(
    fresh_migrated_db: str, postgres_container: str, authored_release: Path
) -> None:
    first = await apply(fresh_migrated_db)
    quest = next(
        row for row in json.loads((authored_release / "quests.json").read_text()) if row["id"] == "fixture_bell"
    )
    del quest["stages"][2]["completion_conditions"]["options"]["fixture_ring"]
    replace_row(authored_release, "quests", quest["id"], stages=quest["stages"])
    other_database = await asyncpg.connect(postgres_container, server_settings={"application_name": DM_RELEASE_LEASE})
    try:
        await other_database.execute("SELECT pg_advisory_lock_shared($1, $2)", CONTENT_RELEASE_LOCK_CLASS, first)
        assert await apply(fresh_migrated_db) > first
    finally:
        await other_database.close()


async def test_a_recorded_release_refuses_an_already_open_unpinned_pool(
    fresh_migrated_db: str, authored_release: Path
) -> None:
    release_id = await apply(fresh_migrated_db)
    pool = await db.get_pool()
    assert await pool.fetchval("SELECT current_schema()") == "public"
    with pytest.raises(RuntimeError, match=f"Content release {release_id} must be pinned before opening"):
        await capture()
