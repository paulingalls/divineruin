"""Drive market acceptance through the registered world process and checked releases."""

import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import asyncpg
import pytest
from acceptance._world_loop_harness import STEP, Child, Harness, completed
from acceptance.content_plan_state import read_catalog, write_catalog
from acceptance.release_snapshot_fixtures import apply
from acceptance.release_snapshot_fixtures import authored_release as authored_release

JOB = "market_events"
ISLE = "fixture_isle"
CRAGS = "fixture_crags"
BANDITS = "fixture_market_bandits"
DAY = timedelta(days=2)
FIRST = datetime(2026, 3, 3, 10, tzinfo=UTC)


def dawn(day: int) -> datetime:
    return FIRST + (day - 1) * DAY


def market(event_id: str, *, once: bool = False, **overrides: object) -> dict:
    return {
        "id": event_id,
        "name": event_id.replace("_", " ").title(),
        "type": "economic",
        "trigger": "world_tick",
        "description": "This text describes the template.",
        "dm_instructions": {"mood": "quiet", "key_beats": []},
        "world_effects": [],
        "once": once,
        "market": {
            "regions": [ISLE],
            "daily_chance": 1,
            "active_min_days": 3,
            "active_max_days": 3,
            "recovery_days": 2,
            "cooldown_days": 5,
            "multipliers": {"travel": 1.6},
            "active_line": "The carts have stopped.",
            "recovery_line": "The carts are rolling again.",
            **overrides,
        },
    }


@pytest.fixture
async def loop(authored_release: Path, fresh_migrated_db: str, tmp_path: Path) -> AsyncIterator[Harness]:
    conn = await asyncpg.connect(fresh_migrated_db)
    harness = Harness(fresh_migrated_db, conn, tmp_path)
    try:
        yield harness
    finally:
        for child in harness.children:
            await child.close()
        await conn.close()


async def publish(loop: Harness, content: Path, *events: dict) -> None:
    scripted = [row for row in read_catalog(content, "events") if row["type"] != "economic"]
    write_catalog(content, "events", [*scripted, *events])
    await apply(loop.dsn)


async def start(loop: Harness, at: datetime) -> Child:
    child = await loop.start(at, production_jobs=True)
    running = await child.wait(lambda row: row.get("event") == "loop_running")
    assert JOB in running["jobs"]
    return child


async def advance(child: Child, since: datetime, until: datetime) -> None:
    await child.turn(until)
    await completed(child, JOB, until, ticks=(until - since) // STEP)


async def occurrences(loop: Harness) -> list[tuple]:
    rows = await loop.db.fetch(
        "SELECT event_id, region_id, start_day, active_days, recovery_days, data "
        "FROM public.market_events ORDER BY start_day, event_id, region_id"
    )
    return [(*tuple(row)[:-1], json.loads(row["data"])) for row in rows]


async def news(loop: Harness) -> list[tuple]:
    rows = await loop.db.fetch("SELECT event_id, timestamp, data FROM public.world_events_log ORDER BY id")
    return [(row["event_id"], row["timestamp"], json.loads(row["data"])) for row in rows]


def edit_clock(content: Path, **changes: object) -> None:
    path = content / "world_clock.json"
    write_catalog(content, "world_clock", {**json.loads(path.read_text()), **changes})
