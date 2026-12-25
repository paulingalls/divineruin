# proof-family: catalog-seeding
"""Race live holding writes against catalog removal on separate connections."""

import asyncio
from pathlib import Path

import asyncpg
import pytest
from acceptance._seed_snapshot import seed_content
from acceptance.content_plan_state import read_catalog, snapshot, write_catalog
from acceptance.first_episode_harness import until
from acceptance.release_snapshot_fixtures import apply, replace_row
from acceptance.release_snapshot_fixtures import authored_release as authored_release
from acceptance.seeds import seed_player_with_pools
from acceptance.test_content_removal import ITEM, REGION, append_item, omit

import db_mutations


async def seed_exit() -> int:
    try:
        await seed_content.main()
    except SystemExit as refusal:
        assert refusal.code == 1
        return 1
    return 0


@pytest.mark.parametrize("foreign_key", [False, True], ids=["inventory", "cascade-child"])
async def test_removal_waits_for_first_holding(
    authored_release: Path, fresh_migrated_db: str, capsys: pytest.CaptureFixture[str], foreign_key: bool
) -> None:
    content = authored_release
    append_item(content)
    replace_row(content, "items", ITEM, retired={})
    regions = read_catalog(content, "regions")
    write_catalog(content, "regions", [*regions, dict(regions[0], id=REGION)])
    await apply(fresh_migrated_db)
    omit(content, "items" if not foreign_key else "regions", REGION if foreign_key else ITEM)
    async with asyncio.timeout(12), asyncio.TaskGroup() as tasks:
        conn = await asyncpg.connect(fresh_migrated_db)
        try:
            await seed_player_with_pools(conn, player_id="writer", class_="warrior", location_id="fixture_quay")
            if foreign_key:
                await conn.execute(
                    """CREATE TABLE player_region_probe (player_id text,
                        region_id text REFERENCES regions(id) ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED)"""
                )
            before = await snapshot(conn)
            async with conn.transaction():
                if foreign_key:
                    await conn.execute("INSERT INTO player_region_probe VALUES ('writer', $1)", REGION)
                else:
                    await db_mutations.add_inventory_item("writer", ITEM, 1, tainted=False, conn=conn)
                writer = await snapshot(conn)
                capsys.readouterr()
                removing = tasks.create_task(seed_exit())
                await until(lambda: "Content removal is waiting for live play" in capsys.readouterr().out)
                assert not removing.done()
            assert await removing == 1
            reason = "deletion would cascade to player rows" if foreign_key else "still held"
            assert f"{REGION if foreign_key else ITEM}: {reason} (1 player)" in capsys.readouterr().out
            assert writer != before and await snapshot(conn) == writer
        finally:
            await conn.close()


async def test_holding_writer_waits_until_the_removal_transaction_finishes(
    authored_release: Path, fresh_migrated_db: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    import content_removal  # type: ignore[import-not-found]

    content = authored_release
    append_item(content)
    replace_row(content, "items", ITEM, retired={})
    await apply(fresh_migrated_db)
    omit(content, "items", ITEM)
    delete = content_removal.delete_removed
    ready = asyncio.Event()
    release_seed = asyncio.Event()
    seed_pid = None

    async def pause_deletion(conn, removals, proposed):
        nonlocal seed_pid
        seed_pid = conn.get_server_pid()
        ready.set()
        await release_seed.wait()
        await delete(conn, removals, proposed)

    monkeypatch.setattr(content_removal, "delete_removed", pause_deletion)
    async with asyncio.timeout(12), asyncio.TaskGroup() as tasks:
        observer = await asyncpg.connect(fresh_migrated_db)
        writer = await asyncpg.connect(fresh_migrated_db)
        try:
            await seed_player_with_pools(observer, player_id="writer", class_="warrior", location_id="fixture_quay")
            removing = tasks.create_task(seed_exit())
            await ready.wait()
            insert = tasks.create_task(db_mutations.add_inventory_item("writer", ITEM, 1, tainted=False, conn=writer))
            while not (blockers := await observer.fetchval("SELECT pg_blocking_pids($1)", writer.get_server_pid())):
                assert not insert.done(), "inventory write passed the removal lock"
                await asyncio.sleep(0.02)
            assert blockers == [seed_pid]
            assert (
                await observer.fetchval(
                    "SELECT relation::regclass::text FROM pg_locks WHERE pid=$1 AND NOT granted",
                    writer.get_server_pid(),
                )
                == "player_inventory"
            )
            insert.cancel()
            await asyncio.gather(insert, return_exceptions=True)
            release_seed.set()
            assert await removing == 0
            assert not await observer.fetchval("SELECT EXISTS (SELECT FROM items WHERE id=$1)", ITEM)
            assert not await observer.fetchval("SELECT EXISTS (SELECT FROM player_inventory WHERE item_id=$1)", ITEM)
        finally:
            await writer.close()
            await observer.close()
