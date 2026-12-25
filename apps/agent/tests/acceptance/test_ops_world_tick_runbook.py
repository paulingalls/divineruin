# proof-family: operations
"""Run the operator's SQL against persisted state and the real world process."""

import asyncio
import json
import re
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import NamedTuple

import asyncpg
from acceptance._world_loop_harness import ROOT, STEP, Harness, completed
from acceptance._world_loop_harness import world as world
from acceptance.corruption_loop_fixtures import EVENT, crossing, drift, levels, release
from acceptance.corruption_loop_fixtures import JOB as CORRUPTION_JOB
from acceptance.market_loop_fixtures import (
    BANDITS,
    CRAGS,
    DAY,
    ISLE,
    advance,
    edit_clock,
    market,
    news,
    occurrences,
    publish,
    start,
)
from acceptance.market_loop_fixtures import JOB as MARKET_JOB
from acceptance.market_loop_fixtures import authored_release as authored_release
from acceptance.market_loop_fixtures import loop as loop

from db_mutations import log_world_event
from world_loop_worker import JOBS

JOB = "gathering_respawn"
BRUSH = "fixture_path_brush"


class RunbookSQL(NamedTuple):
    inspect: str
    restore_corruption: str
    clear_corruption: str
    clean_corruption: str
    reset: str
    clean_nodes: str
    clean_market: str


def runbook_sql() -> RunbookSQL:
    text = (ROOT / "docs/ops/world-tick.md").read_text()
    blocks = re.findall(r"^ *```sql\n(.*?)^ *```$", text, re.MULTILINE | re.DOTALL)
    assert len(blocks) == len(RunbookSQL._fields), "Expected one SQL block per operator action"
    return RunbookSQL(*blocks)


async def current_boundary(conn: asyncpg.Connection) -> datetime:
    now = await conn.fetchval("SELECT now()")
    assert isinstance(now, datetime)
    return JOBS[0].boundary(now)


async def test_runbook_watermark_reset_skips_span_then_ticks(world: Harness) -> None:
    sql = runbook_sql()
    boundary = await current_boundary(world.db)
    lagging, future = world.jobs
    await world.seed(boundary - 6 * STEP, lagging)
    await world.seed(boundary + 6 * STEP, future)

    rows = {row["job_name"]: row for row in await world.db.fetch(sql.inspect)}
    assert rows[lagging]["last_completed_at"] == boundary - 6 * STEP
    assert rows[future]["last_completed_at"] == boundary + 6 * STEP
    assert rows[lagging]["age"] >= 6 * STEP and rows[lagging]["future"] is False
    assert rows[future]["age"] < timedelta() and rows[future]["future"] is True

    child = await world.start(boundary)
    await completed(child, lagging, boundary, ticks=6)
    await child.wait(lambda row: row.get("message", "").startswith(f"Future watermark for {future}:"))
    await child.close()
    neighbor = await world.state(lagging)
    assert neighbor[:2] == (6, boundary)
    deleted = await world.db.fetch(sql.reset, future)
    assert await world.state(lagging) == neighbor
    assert [(row["job_name"], row["last_completed_at"]) for row in deleted] == [(future, boundary + 6 * STEP)]
    assert (await world.state(future))[:2] == (0, None)

    restarted = await world.start(boundary)
    await world.state(future, ticks=0, boundary=boundary)
    assert all(row["job"] != future for row in restarted.events("job_run"))
    await restarted.turn(boundary + STEP)
    await completed(restarted, future, boundary + STEP)
    assert (await world.state(future))[:2] == (1, boundary + STEP)


async def nodes(conn: asyncpg.Connection) -> dict[str, dict]:
    return {
        row["id"]: json.loads(row["data"]) for row in await conn.fetch("SELECT id, data FROM public.gathering_nodes")
    }


async def test_runbook_future_node_cleanup_allows_gathering_pass(world: Harness) -> None:
    sql = runbook_sql()
    boundary = await current_boundary(world.db)
    originals = await nodes(world.db)
    prior_watermark = await world.db.fetchrow("SELECT * FROM public.world_tick_watermarks WHERE job_name = $1", JOB)
    earlier_id = "runbook_earlier_node"
    future = dict(originals[BRUSH], depleted_at=(boundary + 6 * STEP).isoformat())
    earlier = dict(originals[BRUSH], id=earlier_id, depleted_at=(boundary - STEP).isoformat())
    try:
        await world.db.execute("UPDATE public.gathering_nodes SET data = $2 WHERE id = $1", BRUSH, json.dumps(future))
        await world.db.execute(
            "INSERT INTO public.gathering_nodes (id, data) VALUES ($1, $2)", earlier_id, json.dumps(earlier)
        )
        await world.db.execute("DELETE FROM public.world_tick_watermarks WHERE job_name = $1", JOB)
        await world.seed(boundary - STEP, JOB)

        child = await world.start(boundary, production_jobs=True)
        error = await child.wait(lambda row: row.get("message") == f"World job {JOB} failure_count=1: ValueError")
        assert "gathering_respawn.py:" in error["stack"]
        await child.wait(lambda row: row.get("event") == "job_run" and row["job"] == JOB and row["outcome"] == "failed")
        await child.close()
        query = "SELECT last_completed_at FROM public.world_tick_watermarks WHERE job_name = $1"
        assert await world.db.fetchval(query, JOB) == boundary - STEP

        repaired = await world.db.fetch(sql.clean_nodes)
        assert await nodes(world.db) == {**originals, earlier_id: earlier}
        assert [row["id"] for row in repaired] == [BRUSH]

        restarted = await world.start(boundary, production_jobs=True)
        await completed(restarted, JOB, boundary)
        assert await world.db.fetchval(query, JOB) == boundary
        assert await nodes(world.db) == {
            **originals,
            BRUSH: dict(originals[BRUSH], depleted_at=boundary.isoformat()),
            earlier_id: earlier,
        }
    finally:
        for child in world.children:
            await child.close()
        await world.db.execute("DELETE FROM public.world_tick_watermarks WHERE job_name = $1", JOB)
        if prior_watermark is not None:
            await world.db.execute(
                """INSERT INTO public.world_tick_watermarks (job_name, last_completed_at, updated_at)
                   VALUES ($1, $2, $3)""",
                JOB,
                prior_watermark["last_completed_at"],
                prior_watermark["updated_at"],
            )
        await world.db.execute("DELETE FROM public.gathering_nodes WHERE id = $1", earlier_id)
        await world.db.execute(
            "UPDATE public.gathering_nodes SET data = $2 WHERE id = $1", BRUSH, json.dumps(originals[BRUSH])
        )


async def test_runbook_market_cleanup_preserves_current_occurrence(loop: Harness, authored_release: Path) -> None:
    current = await current_boundary(loop.db)
    future = current + DAY
    edit_clock(authored_release, epoch=(current - timedelta(hours=10)).isoformat())
    await publish(loop, authored_release, market(BANDITS, active_min_days=1, active_max_days=1, once=True))
    prior = current - STEP
    await loop.seed(prior, MARKET_JOB)
    worker = await start(loop, current)
    await completed(worker, MARKET_JOB, current)
    saved = await occurrences(loop)
    history = await news(loop)
    assert len(saved) == len(history) == 1

    await publish(loop, authored_release, market(BANDITS, once=True), market("future_market", once=True))
    await advance(worker, current, future)
    await worker.close()
    assert len(await occurrences(loop)) == 2 and len(await news(loop)) == 3
    quest_news = {"type": "quest", "description": "A bell rings in the hills."}
    await log_world_event("bell_rings", quest_news, conn=loop.db, at=future)
    removed = await loop.db.fetch(runbook_sql().clean_market, 1)
    assert sorted(tuple(row) for row in removed) == [
        ("news", BANDITS),
        ("news", "future_market"),
        ("occurrence", "future_market"),
    ]
    assert await occurrences(loop) == saved
    assert await news(loop) == [*history, ("bell_rings", future, quest_news)]


async def test_runbook_corruption_restores_backup_and_resumes_from_it(loop: Harness, authored_release: Path) -> None:
    sql = runbook_sql()
    boundary = await current_boundary(loop.db)
    future = boundary + 10 * STEP
    earlier = "The Isle's wells begin to echo."
    later = "The Isle's wells go still."
    await release(
        loop,
        authored_release,
        **{ISLE: drift(3, 1, (4, earlier, "The echo fades."), (8, later, "The wells murmur again."))},
    )
    await loop.seed(boundary - STEP, CORRUPTION_JOB, MARKET_JOB)
    worker = await loop.start(boundary, production_jobs=True)
    await completed(worker, CORRUPTION_JOB, boundary)
    await completed(worker, MARKET_JOB, boundary)
    backup = (await levels(loop))[ISLE]
    assert backup == Decimal(4)
    history = await news(loop)
    assert history == [crossing(boundary, ISLE, earlier)]
    await loop.db.execute("""
        UPDATE public.region_state SET data = data || '{"tension": 2}' WHERE region_id = 'fixture_isle';
        INSERT INTO public.region_state (region_id, data) VALUES
            ('fixture_crags', '{"tension": 3}'), ('unaffected_moor', '{"corruption": 2}');
    """)
    await release(loop, authored_release, **{CRAGS: drift(1, 1)})
    await worker.turn(future)
    await completed(worker, CORRUPTION_JOB, future, ticks=10)
    await completed(worker, MARKET_JOB, future, ticks=10)
    await worker.close()
    assert await levels(loop) == {ISLE: Decimal(10), CRAGS: Decimal(10), "unaffected_moor": Decimal(2)}
    assert await news(loop) == [*history, crossing(boundary + 4 * STEP, ISLE, later)]

    other_news = {"type": "quest", "description": "A bell rings in the hills."}
    at_now = {"type": "corruption", "region": CRAGS, "description": "The Crags hum."}
    async with loop.db.transaction():
        corrected = await loop.db.fetchval("SELECT now()")
        await log_world_event(EVENT, at_now, conn=loop.db, at=corrected)
        await log_world_event("bell_rings", other_news, conn=loop.db, at=future)
        assert [tuple(row) for row in await loop.db.fetch(sql.restore_corruption, ISLE, backup)] == [(ISLE, backup)]
        assert [row["region_id"] for row in await loop.db.fetch(sql.clear_corruption, [CRAGS])] == [CRAGS]
        assert [tuple(row) for row in await loop.db.fetch(sql.clean_corruption)] == [(EVENT, boundary + 4 * STEP, ISLE)]
        assert [tuple(row) for row in await loop.db.fetch(sql.reset, CORRUPTION_JOB)] == [(CORRUPTION_JOB, future)]

    assert await levels(loop) == {ISLE: backup, CRAGS: None, "unaffected_moor": Decimal(2)}
    assert await news(loop) == [*history, (EVENT, corrected, at_now), ("bell_rings", future, other_news)]
    watermark = "SELECT last_completed_at FROM public.world_tick_watermarks WHERE job_name = $1"
    assert await loop.db.fetchval(watermark, MARKET_JOB) == future
    worker = await loop.start(boundary, production_jobs=True)
    await worker.wait(lambda row: row.get("message", "").startswith(f"Future watermark for {MARKET_JOB}:"))
    # Corruption initializes after market in this pass, so use the committed watermark as the rendezvous.
    async with asyncio.timeout(8):
        while await loop.db.fetchval(watermark, CORRUPTION_JOB) != boundary:
            await asyncio.sleep(0.05)
    assert (await levels(loop))[ISLE] == backup
    assert not worker.events("job_run")
    await worker.turn(boundary + STEP)
    await completed(worker, CORRUPTION_JOB, boundary + STEP)
    assert await levels(loop) == {ISLE: Decimal(5), CRAGS: Decimal(2), "unaffected_moor": Decimal(2)}
    assert await news(loop) == [*history, (EVENT, corrected, at_now), ("bell_rings", future, other_news)]
    siblings = await loop.db.fetch(
        "SELECT data->>'tension' FROM public.region_state WHERE region_id = ANY($1) ORDER BY region_id", [ISLE, CRAGS]
    )
    assert [row[0] for row in siblings] == ["3", "2"]
