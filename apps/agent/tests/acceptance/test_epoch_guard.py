# proof-family: catalog-seeding
"""Production reseeds preserve the live calendar through the seed CLI."""

import asyncio
import json
import os
import shutil
import sys
from datetime import datetime
from pathlib import Path
from uuid import uuid4

import asyncpg
import pytest
from acceptance._seed_snapshot import rows
from pack_files import scratch_pack

import aethos_clock as clock
from traveling_merchant import Opening, opening, parse_itinerary

pytestmark = pytest.mark.pack_acceptance
ROOT = Path(__file__).resolve().parents[4]
MIGRATION = ROOT / "scripts/migrations/112_long_day.sql"


async def run_seed(dsn: str, content: Path) -> tuple[int, str]:
    env = {
        **os.environ,
        "DATABASE_URL": dsn,
        "GAME_PACK_DIR": str(content.parent),
        "SEED_PRODUCTION": "1",
        "RELEASE_VERSION": "test-release",
        "CONTENT_APPLIED_BY": "test@localhost",
        "REDIS_URL": os.environ["REDIS_URL"],
        "CONTENT_CACHE_PREFIX": f"epoch-guard-{uuid4().hex}:",
        "ALLOW_PAID_TESTS": "",
        "REQUIRE_REAL_LLM": "",
    }
    env.pop("CONTENT_RELEASE", None)
    child = await asyncio.create_subprocess_exec(
        sys.executable,
        "scripts/seed_content.py",
        cwd=ROOT,
        env=env,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    try:
        async with asyncio.timeout(90):
            output, _ = await child.communicate()
    finally:
        if child.returncode is None:
            child.kill()
            await child.communicate()
    assert child.returncode is not None
    return child.returncode, output.decode()


@pytest.fixture
def content(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    return scratch_pack(tmp_path / "pack", monkeypatch)


def write_clock(content: Path, requested: dict) -> None:
    (content / "world_clock.json").write_text(json.dumps(requested))


def assert_refusal(receipt: tuple[int, str], field: str, stored: str | int, requested: str | int) -> None:
    code, output = receipt
    assert code != 0, f"world_clock.{field} unexpectedly committed:\n{output}"
    assert f"world_clock.{field}" in output, output
    assert f"stored={stored}" in output, output
    assert f"requested={requested}" in output, output


async def test_production_reseed_refuses_clock_changes_atomically(fresh_migrated_db: str, content: Path) -> None:
    dsn = fresh_migrated_db
    code, output = await run_seed(dsn, content)
    assert code == 0, output
    before = await rows(dsn)
    stored = before["world_clock"][0]["data"]
    locations = content / "locations.json"
    changed = json.loads(locations.read_text())
    changed[0]["description"] += " A bell rings twice."
    locations.write_text(json.dumps(changed))

    for field, value in (("epoch", "2026-01-02T00:00:00-05:00"), ("day_start_hour", 5), ("day_length_hours", 24)):
        write_clock(content, {**stored, field: value})
        assert_refusal(await run_seed(dsn, content), field, stored[field], value)
        assert await rows(dsn) == before


def calendar_reading(snapshot: dict, instant: datetime) -> tuple[int, str, Opening]:
    clock.install_world_clock(snapshot["world_clock"][0]["data"])
    npc = next(row["data"] for row in snapshot["npcs"] if row["id"] == "traveling_merchant")
    itinerary = parse_itinerary("traveling_merchant", npc)
    assert itinerary is not None
    return clock.aethos_day(instant), clock.period(instant), opening("traveling_merchant", itinerary, instant)


async def test_production_reseed_accepts_equal_instant_and_tuning(
    fresh_migrated_db: str, content: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dsn = fresh_migrated_db
    code, output = await run_seed(dsn, content)
    assert code == 0, output
    initial = await rows(dsn)
    requested = initial["world_clock"][0]["data"]
    monkeypatch.setattr(clock, "_clock", None)
    instant = datetime.fromisoformat("2026-01-19T12:00:00-05:00")
    before = calendar_reading(initial, instant)
    assert before[:2] == (10, "dawn")
    assert before[2].visit_id == "traveling_merchant:visit:10"

    for change in (
        {"epoch": "2026-01-01T05:00:00+00:00"},
        {"season_length_days": 8},
        {"periods": {**requested["periods"], "morning": 9}},
    ):
        requested = {**requested, **change}
        write_clock(content, requested)
        code, output = await run_seed(dsn, content)
        assert code == 0, output
        after = await rows(dsn)
        assert after["world_clock"][0]["data"] == requested
        if "epoch" in change:
            assert calendar_reading(after, instant) == before


async def test_concurrent_first_production_seeds_commit_one_epoch(fresh_migrated_db: str, content: Path) -> None:
    dsn = fresh_migrated_db
    first = json.loads((content / "world_clock.json").read_text())
    second = {**first, "epoch": "2026-01-02T00:00:00-05:00"}
    other_content = content.parents[1] / "other-pack" / "content"
    shutil.copytree(content, other_content)
    shutil.copytree(content.parent / "media", other_content.parent / "media")
    write_clock(other_content, second)

    conn = await asyncpg.connect(dsn)
    try:
        async with asyncio.TaskGroup() as seeds:
            async with conn.transaction():
                assert await conn.fetchval("SELECT count(*) FROM world_clock") == 0
                await conn.execute("LOCK TABLE world_clock IN ACCESS EXCLUSIVE MODE")
                a = seeds.create_task(run_seed(dsn, content))
                b = seeds.create_task(run_seed(dsn, other_content))
                async with asyncio.timeout(45):
                    while True:
                        await conn.execute("SELECT pg_stat_clear_snapshot()")
                        waiting = await conn.fetchval(
                            "SELECT count(*) FROM pg_stat_activity "
                            "WHERE datname = current_database() AND wait_event_type = 'Lock'"
                        )
                        if waiting == 2:
                            break
                        await asyncio.sleep(0.05)
    finally:
        await conn.close()

    receipts = (a.result(), b.result())
    assert sorted(code for code, _ in receipts) == [0, 1], receipts
    winner, loser = (0, 1) if receipts[0][0] == 0 else (1, 0)
    candidates = (first, second)
    assert (await rows(dsn))["world_clock"] == [{"id": "world_clock", "data": candidates[winner]}]
    assert_refusal(receipts[loser], "epoch", candidates[winner]["epoch"], candidates[loser]["epoch"])


async def test_production_seed_accepts_migrated_clock(fresh_migrated_db: str, content: Path) -> None:
    dsn = fresh_migrated_db
    legacy = {"epoch": "2026-01-01T00:00:00-05:00", "day_start_hour": 6}
    conn = await asyncpg.connect(dsn)
    try:
        await conn.execute("INSERT INTO world_clock (id, data) VALUES ('world_clock', $1::jsonb)", json.dumps(legacy))
        await conn.execute(MIGRATION.read_text())
    finally:
        await conn.close()

    code, output = await run_seed(dsn, content)
    assert code == 0, output
    assert (await rows(dsn))["world_clock"][0]["data"] == json.loads((content / "world_clock.json").read_text())
