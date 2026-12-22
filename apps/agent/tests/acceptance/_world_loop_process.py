"""Test child for the real world worker, with a controlled clock and callback pauses."""

import asyncio
import json
import os
import sys
from datetime import datetime, timedelta

import asyncpg

from world_loop import Job
from world_loop_worker import main

CADENCE = timedelta(minutes=10)
SECRET = "world_loop_private_exception_probe"


async def run_child() -> None:
    settings = json.loads(os.environ["WORLD_LOOP_PROBE"])
    instant = datetime.fromisoformat(settings["now"])
    before = settings.get("before")
    after = settings.get("after")
    fail = settings.get("fail")
    release = asyncio.Event()

    def clock() -> datetime:
        return instant

    async def controls() -> None:
        reader = asyncio.StreamReader()
        loop = asyncio.get_running_loop()
        await loop.connect_read_pipe(lambda: asyncio.StreamReaderProtocol(reader), sys.stdin)
        while line := await reader.readline():
            data = json.loads(line)
            if "now" in data:
                instant_at_pass = datetime.fromisoformat(data["now"])
                set_turn(instant_at_pass, data.get("before"), data.get("after"), data.get("fail"))
            if data.get("release"):
                release.set()

    def set_turn(at: datetime, pause_before: str | None, pause_after: str | None, failing: str | None) -> None:
        nonlocal instant, before, after, fail
        instant, before, after, fail = at, pause_before, pause_after, failing

    async def pause(conn: asyncpg.Connection, job: str, phase: str) -> None:
        release.clear()
        pid = await conn.fetchval("SELECT pg_backend_pid()")
        print(json.dumps({"event": phase, "job": job, "pid": pid}), flush=True)
        await release.wait()

    def make_job(name: str) -> Job:
        async def run(conn: asyncpg.Connection, since: datetime, until: datetime) -> None:
            pause_before, pause_after, failing = before, after, fail
            if pause_before == name:
                await pause(conn, name, "before")
            ticks = -((since - until) // CADENCE)
            await conn.execute("UPDATE world_loop_test_counter SET ticks = ticks + $2 WHERE name = $1", name, ticks)
            if pause_after == name:
                await pause(conn, name, "after")
            if failing == name:
                raise ValueError(SECRET)

        return Job(name, CADENCE, run)

    control_task = asyncio.create_task(controls())
    try:
        if settings["jobs"] is None:
            await main(clock=clock)
        else:
            await main(tuple(make_job(name) for name in settings["jobs"]), clock)
    finally:
        control_task.cancel()
        await asyncio.gather(control_task, return_exceptions=True)


if __name__ == "__main__":
    asyncio.run(run_child())
