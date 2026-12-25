# proof-family: operations
"""Measure complete production world passes on the shipped pack."""

from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

import pytest
from acceptance._seed_snapshot import seed_content
from acceptance._world_loop_harness import STEP, completed
from acceptance.test_node_respawn import worker

from world_loop_worker import JOBS

pytestmark = pytest.mark.pack_acceptance


async def test_world_passes_under_ten_seconds(fresh_migrated_db: str, tmp_path: Path) -> None:
    async with worker(fresh_migrated_db, tmp_path) as world:
        await seed_content.seed(world.db)
        names = [job.name for job in JOBS]
        assert "corruption" in names
        since = JOBS[0].boundary(datetime.now(UTC))
        ordinary = since + STEP
        catch_up = ordinary + 4320 * STEP
        await world.db.execute("UPDATE public.gathering_nodes SET data = jsonb_set(data, '{quantity}', '0')")
        await world.seed(since, *names)
        child = await world.start(ordinary, production_jobs=True)
        for name in names:
            await completed(child, name, ordinary)
        await child.turn(catch_up)
        for name in names:
            await completed(child, name, catch_up, ticks=4320)
        await child.close()

        receipts = child.events("job_run")
        assert len(receipts) == 2 * len(names)
        for start, end, ticks in ((since, ordinary, 1), (ordinary, catch_up, 4320)):
            rows = [row for row in receipts if row["span_end"] == end.isoformat()]
            assert Counter(row["job"] for row in rows) == Counter(names)
            assert all(row["span_start"] == start.isoformat() for row in rows)
            assert all(row["outcome"] == "completed" and row["ticks_elapsed"] == ticks for row in rows)
            durations = {row["job"]: row["duration"] for row in rows}
            assert all(seconds > 0 for seconds in durations.values())
            total = sum(durations.values())
            print(f"{ticks} ticks: {durations}, total {total:.6f}s")
            assert total < 10, durations

        authored = await world.db.fetch("SELECT id FROM public.regions WHERE data ? 'corruption'")
        actual = await world.db.fetch("SELECT region_id FROM public.region_state WHERE data ? 'corruption'")
        assert authored
        assert {row["region_id"] for row in actual} == {row["id"] for row in authored}

        nodes = await world.db.fetch("""
            SELECT id, (data->>'quantity')::integer AS quantity, (data->>'capacity')::integer AS capacity
            FROM public.gathering_nodes WHERE (data->>'respawn_days')::integer > 0
        """)
        assert nodes
        assert all(node["quantity"] == node["capacity"] for node in nodes), [dict(node) for node in nodes]
