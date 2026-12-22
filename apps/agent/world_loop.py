"""Run world jobs on a cadence grid under one PostgreSQL session lock."""

import asyncio
import json
import logging
from collections import Counter
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from time import monotonic

import asyncpg

import aethos_clock
import error_line
from advisory_locks import WORLD_LOOP

logger = logging.getLogger("divineruin.world")
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
POLL_SECONDS = 1
# A host that vanishes without closing TCP keeps the lock until the server's keepalive gives up:
# about two hours by default, about one minute here.
SESSION_SETTINGS = {
    "lock_timeout": "1s",
    "tcp_keepalives_idle": "30",
    "tcp_keepalives_interval": "10",
    "tcp_keepalives_count": "3",
}


@dataclass(frozen=True, slots=True)
class Job:
    """Apply durable effects using conn and leave its transaction to the loop."""

    name: str
    cadence: timedelta
    run: Callable[[asyncpg.Connection, datetime, datetime], Awaitable[None]]

    def boundary(self, instant: datetime) -> datetime:
        return EPOCH + ((instant - EPOCH) // self.cadence) * self.cadence


def _log(event: str, **fields: object) -> None:
    logger.info(json.dumps({"service": "world", "event": event, **fields}))


async def _poll(stop: asyncio.Event) -> None:
    try:
        await asyncio.wait_for(stop.wait(), POLL_SECONDS)
    except TimeoutError:
        pass


async def _acquire(conn: asyncpg.Connection, stop: asyncio.Event) -> bool:
    standing_by = False
    while not stop.is_set():
        if await conn.fetchval("SELECT pg_try_advisory_lock($1::int, 0)", WORLD_LOOP):
            _log("lock_acquired")
            return True
        if not standing_by:
            _log("standing_by")
            standing_by = True
        await _poll(stop)
    return False


async def _run_job(
    conn: asyncpg.Connection,
    job: Job,
    boundary: datetime,
    now: datetime,
    failures: Counter[str],
) -> bool:
    started = monotonic()
    fields: dict[str, object] = {}
    catch_up = False
    try:
        async with conn.transaction():
            since = await conn.fetchval(
                "SELECT last_completed_at FROM public.world_tick_watermarks WHERE job_name = $1", job.name
            )
            if since is None:
                await conn.execute(
                    "INSERT INTO public.world_tick_watermarks (job_name, last_completed_at) VALUES ($1, $2)",
                    job.name,
                    boundary,
                )
                return False
            if since > now:
                error_line.report(
                    "world",
                    f"Future watermark for {job.name}: stored={since.isoformat()} now={now.isoformat()}",
                    ValueError(),
                )
                return False
            if since >= boundary:
                return False
            catch_up = boundary - since > job.cadence
            fields = {
                "job": job.name,
                "span_start": since.isoformat(),
                "span_end": boundary.isoformat(),
                "ticks_elapsed": (boundary - job.boundary(since)) // job.cadence,
                "lag": (now - boundary).total_seconds(),
            }
            await job.run(conn, since, boundary)
            await conn.execute(
                """UPDATE public.world_tick_watermarks
                   SET last_completed_at = $2, updated_at = now() WHERE job_name = $1""",
                job.name,
                boundary,
            )
    except Exception as exc:
        if conn.is_closed() or not fields:
            raise
        failures[job.name] += 1
        error_line.report("world", f"World job {job.name} failure_count={failures[job.name]}", exc)
        outcome = "failed"
    else:
        outcome = "completed"
    _log("job_run", **fields, outcome=outcome, duration=monotonic() - started, failure_count=failures[job.name])
    return catch_up


async def _run_locked(
    conn: asyncpg.Connection,
    jobs: tuple[Job, ...],
    stop: asyncio.Event,
    clock: Callable[[], datetime],
    failures: Counter[str],
) -> None:
    previous = None
    while not stop.is_set():
        if conn.is_closed():
            raise ConnectionError("World lock session closed")
        now = clock()
        boundaries = tuple(job.boundary(now) for job in jobs)
        if boundaries != previous:
            previous = boundaries
            caught_up = []
            for job, boundary in zip(jobs, boundaries, strict=True):
                if stop.is_set():
                    break
                if await _run_job(conn, job, boundary, now, failures):
                    caught_up.append(job.name)
            if caught_up:
                _log("catch_up", jobs=caught_up)
        await _poll(stop)


async def run_world_loop(
    dsn: str,
    jobs: tuple[Job, ...],
    stop: asyncio.Event,
    clock: Callable[[], datetime] = aethos_clock.now,
) -> None:
    if len({job.name for job in jobs}) != len(jobs) or any(job.cadence <= timedelta() for job in jobs):
        raise ValueError("World jobs require unique names and positive cadences")
    failures: Counter[str] = Counter()
    while not stop.is_set():
        try:
            conn = await asyncpg.connect(dsn, timeout=3, server_settings=SESSION_SETTINGS)
        except (
            OSError,
            asyncpg.PostgresConnectionError,
            asyncpg.CannotConnectNowError,
            asyncpg.TooManyConnectionsError,
        ) as exc:
            error_line.report("world", "World lock connection unavailable", exc)
        else:
            try:
                if await _acquire(conn, stop):
                    _log("loop_running", jobs=[job.name for job in jobs])
                    await _run_locked(conn, jobs, stop, clock, failures)
                return
            except Exception as exc:
                if not conn.is_closed():
                    raise
                error_line.report("world", "World lock connection lost", exc)
            finally:
                # Closing the lock session releases every session-level lock it owns.
                await conn.close(timeout=2)
        await _poll(stop)
