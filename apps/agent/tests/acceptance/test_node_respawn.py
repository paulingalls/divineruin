# proof-family: world
"""Shared gathering-node lifecycle through registered gather and world-worker entry points."""

import asyncio
import json
import signal
from collections import Counter
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from pathlib import Path
from uuid import uuid4

import asyncpg
import pytest
from acceptance._seed_snapshot import production_mode, seed_content
from acceptance._world_loop_harness import STEP, B, Child, Harness, completed
from acceptance.seeds import seed_player
from pack_files import scratch_pack
from sample_fixtures import make_context, make_mock_room

import db
import db_mutations_gathering
import db_queries
import world_regions
from check_payloads import Gather, GatherCategory
from check_tools import check

pytestmark = pytest.mark.pack_acceptance

JOB = "gathering_respawn"
HERB = "greyvale_north_herb_garden"
SALVAGE = "greyvale_ruins_salvage"
RESIDUE = "hollow_breach_residue_pool"
T = B + STEP
DAY = timedelta(hours=48)
ORE = {
    "id": "respawn_test_ore",
    "location_id": "greyvale_south_road",
    "node_type": "ore_vein",
    "resource_type": "iron_ore",
    "quantity": 2,
    "discovered": False,
    "respawn_days": 3,
    "capacity": 2,
}


@asynccontextmanager
async def worker(dsn: str, tmp_path: Path) -> AsyncIterator[Harness]:
    conn = await asyncpg.connect(dsn)
    harness = Harness(dsn, conn, tmp_path)
    try:
        yield harness
    finally:
        try:
            await asyncio.gather(*(child.close() for child in harness.children))
        finally:
            await conn.close()


@pytest.fixture
async def world(reset_db_pool: str, tmp_path: Path) -> AsyncIterator[Harness]:
    async with worker(reset_db_pool, tmp_path) as harness:
        nodes = await harness.db.fetch("SELECT * FROM gathering_nodes")
        clock = await harness.db.fetchval("SELECT data FROM world_clock WHERE id = 'world_clock'")
        try:
            yield harness
        finally:
            for child in harness.children:
                await child.close()
            await harness.db.execute("DELETE FROM world_tick_watermarks WHERE job_name = $1", JOB)
            await harness.db.execute("DELETE FROM gathering_nodes WHERE id = $1", ORE["id"])
            await harness.db.executemany(
                "UPDATE gathering_nodes SET data = $2 WHERE id = $1 AND data IS DISTINCT FROM $2",
                [(row["id"], row["data"]) for row in nodes],
            )
            await harness.db.execute("UPDATE world_clock SET data = $1 WHERE id = 'world_clock'", clock)


async def node(world: Harness, node_id: str) -> dict:
    data = await world.db.fetchval("SELECT data FROM gathering_nodes WHERE id = $1", node_id)
    assert isinstance(data, str), node_id
    return json.loads(data)


async def gather(world: Harness, node_id: str, rolls, *, count: int = 1) -> None:
    target = await node(world, node_id)
    player_id = f"respawn_{uuid4().hex}"
    category: GatherCategory = "herbs" if target["node_type"] == "herb_garden" else "metals"
    skill = "nature" if category == "herbs" else "survival"
    pool = await db.get_pool()
    await seed_player(pool, player_id=player_id, location_id=target["location_id"])
    await pool.execute(
        "INSERT INTO skill_advancement (player_id, skill_id, tier, use_counter, narrative_moment_ready) "
        "VALUES ($1, $2, 'expert', 0, FALSE)",
        player_id,
        skill,
    )
    await world_regions.load_regions()
    ctx = make_context(player_id, location_id=target["location_id"], room=make_mock_room())
    materials: Counter[str] = Counter()
    for _ in range(count):
        with rolls({20: 20}):
            receipt = json.loads(await check(ctx, Gather(kind="gather", category=category)))
        assert receipt["node_revealed"] == node_id, receipt
        assert receipt["inventory_updated"] and target["resource_type"] in receipt["materials"]
        materials.update(receipt["materials"])
    for material, quantity in materials.items():
        item = await db_queries.get_inventory_item(player_id, material, conn=pool)
        assert item is not None and item["quantity"] == quantity


async def advance(child: Child, start: datetime, end: datetime) -> None:
    await child.turn(end)
    await completed(child, JOB, end, ticks=(end - start) // STEP)


async def first_pass(world: Harness) -> Child:
    await world.seed(B, JOB)
    child = await world.start(T, production_jobs=True)
    await completed(child, JOB, T)
    return child


async def test_shipped_herbs_refill_at_first_eligible_pass(world: Harness, rolls) -> None:
    await gather(world, HERB, rolls, count=3)
    emptied = await node(world, HERB)
    assert emptied["quantity"] == 0 and "depleted_at" not in emptied

    child = await world.start(B, production_jobs=True)
    await child.wait(lambda event: event.get("event") == "lock_acquired")
    async with asyncio.timeout(4):
        while (
            await world.db.fetchval("SELECT last_completed_at FROM world_tick_watermarks WHERE job_name = $1", JOB) != B
        ):
            await asyncio.sleep(0.05)
    assert await node(world, HERB) == emptied
    await advance(child, B, T)
    assert await node(world, HERB) == dict(emptied, depleted_at=T.isoformat())

    deadline = T + timedelta(hours=96)
    await advance(child, T, deadline - STEP)
    assert await node(world, HERB) == dict(emptied, depleted_at=T.isoformat())
    await advance(child, deadline - STEP, deadline)
    assert await node(world, HERB) == dict(emptied, quantity=3)
    assert emptied["discovered"] is True
    await gather(world, HERB, rolls)


async def test_ore_uses_seeded_day_length(world: Harness, rolls) -> None:
    await world.db.execute("INSERT INTO gathering_nodes (id, data) VALUES ($1, $2)", ORE["id"], json.dumps(ORE))
    await world.db.execute("UPDATE world_clock SET data = jsonb_set(data, '{day_length_hours}', '24')")
    await gather(world, ORE["id"], rolls, count=2)
    await world.db.execute(
        """UPDATE gathering_nodes SET data = data || '{"depleted_at":null}' WHERE id = $1""", ORE["id"]
    )
    child = await first_pass(world)
    deadline = T + timedelta(hours=72)
    await advance(child, T, deadline - STEP)
    assert (await node(world, ORE["id"]))["quantity"] == 0
    await advance(child, deadline - STEP, deadline)
    assert await node(world, ORE["id"]) == dict(ORE, discovered=True)


async def test_later_gather_keeps_first_partial_depletion_stamp(world: Harness, rolls) -> None:
    await gather(world, HERB, rolls)
    child = await first_pass(world)
    later = T + DAY
    await advance(child, T, later)
    await gather(world, HERB, rolls)
    assert (await node(world, HERB))["depleted_at"] == T.isoformat()
    assert (await node(world, HERB))["quantity"] == 1
    await advance(child, later, T + 2 * DAY + STEP)
    assert (await node(world, HERB))["quantity"] == 3


async def test_salvage_and_residue_stay_outside_respawn_cycle(world: Harness, rolls) -> None:
    await gather(world, SALVAGE, rolls, count=2)
    salvage = await node(world, SALVAGE)
    residue = await node(world, RESIDUE)
    assert salvage["quantity"] == 0 and "depleted_at" not in salvage
    child = await first_pass(world)
    await advance(child, T, T + 30 * DAY)
    assert await node(world, SALVAGE) == salvage
    assert await node(world, RESIDUE) == residue


async def test_disabling_respawn_clears_a_previous_wait(world: Harness, rolls) -> None:
    await gather(world, HERB, rolls)
    child = await first_pass(world)
    stamped = await node(world, HERB)
    assert stamped["depleted_at"] == T.isoformat()

    disabled = dict(stamped, respawn_days=0)
    await world.db.execute("UPDATE public.gathering_nodes SET data = $2 WHERE id = $1", HERB, json.dumps(disabled))
    await advance(child, T, T + 2 * DAY + STEP)
    del disabled["depleted_at"]
    assert await node(world, HERB) == disabled


async def test_production_reseed_preserves_running_wait(
    fresh_migrated_db: str, tmp_path: Path, monkeypatch, rolls
) -> None:
    pack = scratch_pack(tmp_path, monkeypatch)
    path = pack / "gathering_nodes.json"
    authored = json.loads(path.read_text())
    spare = dict(ORE, id="respawn_test_spare", location_id="greyvale_ruins_exterior")
    path.write_text(json.dumps([*authored, ORE, spare]))
    production_mode(monkeypatch)
    monkeypatch.setenv("DATABASE_URL", fresh_migrated_db)
    monkeypatch.setenv("CONTENT_CACHE_PREFIX", f"respawn_seed_{uuid4().hex}:")
    await seed_content.main()
    try:
        async with worker(fresh_migrated_db, tmp_path) as world:
            await gather(world, HERB, rolls, count=3)
            await gather(world, spare["id"], rolls)
            child = await first_pass(world)
            revised = [dict(row, capacity=5) if row["id"] == RESIDUE else row for row in authored]
            path.write_text(json.dumps([*revised, ORE, dict(spare, capacity=1, quantity=1)]))
            await seed_content.main()
            assert (await node(world, HERB)).get("depleted_at") == T.isoformat()
            assert await node(world, ORE["id"]) == ORE
            residue = await node(world, RESIDUE)
            assert residue["quantity"] == 4 and residue["capacity"] == 5
            await advance(child, T, T + STEP)
            assert await node(world, RESIDUE) == residue
            assert await node(world, spare["id"]) == dict(spare, capacity=1, quantity=1, discovered=True)

            deadline = T + 2 * DAY
            await advance(child, T + STEP, deadline)
            assert (await node(world, HERB))["quantity"] == 3
            await gather(world, ORE["id"], rolls, count=2)
            await advance(child, deadline, deadline + STEP)
            assert (await node(world, ORE["id"]))["depleted_at"] == (deadline + STEP).isoformat()
            await advance(child, deadline + STEP, deadline + STEP + 3 * DAY)
            assert await node(world, ORE["id"]) == dict(ORE, discovered=True)
    finally:
        await db.close_all()


async def test_restart_refills_once_and_next_depletion_gets_fresh_wait(world: Harness, rolls) -> None:
    await gather(world, HERB, rolls, count=3)
    child = await first_pass(world)
    child.process.send_signal(signal.SIGTERM)
    await child.exit(0)

    resumed = T + 10 * DAY
    child = await world.start(resumed, production_jobs=True)
    await completed(child, JOB, resumed, ticks=(resumed - T) // STEP)
    assert (
        await world.db.fetchval("SELECT last_completed_at FROM world_tick_watermarks WHERE job_name = $1", JOB)
        == resumed
    )
    refilled = await world.db.fetchrow("SELECT * FROM gathering_nodes WHERE id = $1", HERB)
    assert refilled is not None
    data = json.loads(refilled["data"])
    assert data["quantity"] == 3 and "depleted_at" not in data
    await advance(child, resumed, resumed + STEP)
    assert await world.db.fetchrow("SELECT * FROM gathering_nodes WHERE id = $1", HERB) == refilled

    await gather(world, HERB, rolls)
    fresh = resumed + 2 * STEP
    await advance(child, resumed + STEP, fresh)
    assert (await node(world, HERB))["depleted_at"] == fresh.isoformat()
    await advance(child, fresh, fresh + 2 * DAY - STEP)
    assert (await node(world, HERB))["quantity"] == 2
    await advance(child, fresh + 2 * DAY - STEP, fresh + 2 * DAY)
    assert (await node(world, HERB))["quantity"] == 3


async def test_worker_reads_quantity_after_concurrent_gather_commits(world: Harness, monkeypatch, rolls) -> None:
    locked = asyncio.Event()
    release = asyncio.Event()
    mark = db_mutations_gathering.mark_node_discovered
    blocker = None

    async def pause_after_lock(node_id: str, *, conn: asyncpg.Connection) -> None:
        nonlocal blocker
        await mark(node_id, conn=conn)
        blocker = await conn.fetchval("SELECT pg_backend_pid()")
        locked.set()
        await release.wait()

    monkeypatch.setattr(db_mutations_gathering, "mark_node_discovered", pause_after_lock)
    await world.seed(B, JOB)
    child = await world.start(B, production_jobs=True)
    await child.wait(lambda event: event.get("event") == "lock_acquired")
    pending = asyncio.create_task(gather(world, HERB, rolls))
    blocked = False
    try:
        async with asyncio.timeout(4):
            while not locked.is_set():
                if pending.done():
                    await pending
                await asyncio.sleep(0.01)
            await child.turn(T)
            while not child.events("job_run"):
                blocked = await world.db.fetchval(
                    "SELECT EXISTS (SELECT FROM pg_stat_activity WHERE $1 = ANY(pg_blocking_pids(pid)))",
                    blocker,
                )
                if blocked:
                    break
                await asyncio.sleep(0.01)
    finally:
        release.set()
        await pending

    await completed(child, JOB, T)
    state = await node(world, HERB)
    assert state["quantity"] == 2 and state["discovered"] is True
    assert state.get("depleted_at") == T.isoformat()
    assert blocked, child.diagnostic()
    await advance(child, T, T + 2 * DAY)
    assert (await node(world, HERB))["quantity"] == 3
