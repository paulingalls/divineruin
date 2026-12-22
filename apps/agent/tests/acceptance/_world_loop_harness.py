"""Own PostgreSQL observations and child lifecycle for world-loop acceptance."""

import asyncio
import json
import os
import signal
import sys
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import asyncpg
import pytest
from acceptance._world_loop_process import CADENCE
from pack_files import pack_file

ROOT = Path(__file__).resolve().parents[4]
AGENT = ROOT / "apps/agent"
B = datetime(2026, 1, 1, tzinfo=UTC)
STEP = CADENCE


class Child:
    def __init__(self, process: asyncio.subprocess.Process, log_path: Path) -> None:
        self.process = process
        self.lines: list[str] = []
        self.log_path = log_path
        self.changed = asyncio.Event()
        self.drain = asyncio.create_task(self._drain())

    async def _drain(self) -> None:
        assert self.process.stdout is not None
        with self.log_path.open("w") as log:
            while data := await self.process.stdout.readline():
                line = data.decode()
                log.write(line)
                log.flush()
                self.lines.append(line)
                self.changed.set()
        self.changed.set()

    def events(self, event: str | None = None) -> list[dict]:
        objects = [json.loads(line) for line in self.lines if line.startswith("{")]
        return [row for row in objects if event is None or row.get("event") == event]

    async def wait(self, predicate: Callable[[dict], bool], *, after: int = 0) -> dict:
        try:
            async with asyncio.timeout(12):
                while True:
                    self.changed.clear()
                    for row in self.events()[after:]:
                        if predicate(row):
                            return row
                    assert not self.drain.done(), self.diagnostic()
                    await self.changed.wait()
        except TimeoutError:
            pytest.fail(self.diagnostic())

    def diagnostic(self) -> str:
        return f"worker exit={self.process.returncode}, log={self.log_path}\n" + "".join(self.lines[-16:])

    async def send(self, **data: object) -> None:
        assert self.process.stdin is not None
        self.process.stdin.write(json.dumps(data).encode() + b"\n")
        await self.process.stdin.drain()

    async def turn(self, at: datetime, **settings: object) -> None:
        await self.send(now=at.isoformat(), **settings)

    async def exit(self, code: int) -> None:
        await asyncio.wait_for(self.process.wait(), 8)
        await self.drain
        assert self.process.returncode == code, self.diagnostic()

    async def close(self) -> None:
        if self.process.returncode is None:
            self.process.send_signal(signal.SIGTERM)
            await self.send(release=True)
            try:
                await asyncio.wait_for(self.process.wait(), 5)
            except TimeoutError:
                self.process.kill()
                await self.process.wait()
        await self.drain


async def completed(child: Child, job: str, end: datetime, *, ticks: int = 1) -> dict:
    row = await child.wait(
        lambda row: (
            row.get("event") == "job_run"
            and row["job"] == job
            and row["span_end"] == end.isoformat()
            and row["outcome"] == "completed"
        )
    )
    assert row["ticks_elapsed"] == ticks
    return row


class Harness:
    def __init__(self, dsn: str, db: asyncpg.Connection, logs: Path) -> None:
        self.dsn, self.db, self.logs = dsn, db, logs
        self.children: list[Child] = []
        self.prefix = uuid4().hex
        self.jobs = [f"{self.prefix}_{suffix}" for suffix in ("a", "b")]

    async def start(
        self, at: datetime, *, jobs: list[str] | None = None, production_jobs: bool = False, **settings: object
    ) -> Child:
        env = {
            **os.environ,
            "DATABASE_URL": self.dsn,
            "REDIS_URL": os.environ["REDIS_URL"],
            "GAME_PACK_DIR": str(pack_file("").parent if production_jobs else ROOT / "games/fixture"),
            "AGENT_ENV": "development",
            "ALLOW_PAID_TESTS": "",
            "REQUIRE_REAL_LLM": "",
            "PYTHONPATH": str(AGENT),
            "WORLD_LOOP_PROBE": json.dumps(
                {"now": at.isoformat(), "jobs": None if production_jobs else jobs or self.jobs, **settings}
            ),
        }
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "apps/agent/tests/acceptance/_world_loop_process.py",
            cwd=ROOT,
            env=env,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        child = Child(process, self.logs / f"world-worker-{len(self.children)}.log")
        self.children.append(child)
        return child

    async def seed(self, at: datetime, *jobs: str) -> None:
        await self.db.executemany(
            "INSERT INTO public.world_tick_watermarks (job_name, last_completed_at) VALUES ($1, $2)",
            [(job, at) for job in jobs or self.jobs],
        )

    async def state(
        self, job: str, *, ticks: int | None = None, boundary: datetime | None = None
    ) -> tuple[int, datetime | None, datetime | None]:
        async with asyncio.timeout(8):
            while True:
                row = await self.db.fetchrow(
                    """SELECT ticks, last_completed_at, updated_at FROM world_loop_test_counter
                       LEFT JOIN public.world_tick_watermarks ON job_name = name WHERE name = $1""",
                    job,
                )
                assert row is not None
                current = (row["ticks"], row["last_completed_at"], row["updated_at"])
                if ticks is None or (current[0], current[1]) == (ticks, boundary):
                    return current
                assert current[0] <= ticks, current
                await asyncio.sleep(0.05)


@pytest.fixture
async def world(migrated_db: str, tmp_path: Path) -> AsyncIterator[Harness]:
    db = await asyncpg.connect(migrated_db)
    harness = Harness(migrated_db, db, tmp_path)
    try:
        await db.execute(
            "CREATE TABLE IF NOT EXISTS world_loop_test_counter (name text PRIMARY KEY, ticks int DEFAULT 0)"
        )
        await db.executemany("INSERT INTO world_loop_test_counter (name) VALUES ($1)", [(job,) for job in harness.jobs])
        yield harness
    finally:
        try:
            await asyncio.gather(*(child.close() for child in harness.children))
        finally:
            await db.execute("DELETE FROM public.world_tick_watermarks WHERE job_name = ANY($1::text[])", harness.jobs)
            await db.execute("DELETE FROM world_loop_test_counter WHERE name = ANY($1::text[])", harness.jobs)
            await db.close()
