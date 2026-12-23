"""Control the real polling loop from the pickup scenarios."""

import asyncio
import os
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from acceptance.release_pickup_operator import Operator
from acceptance.release_session_peer import ReleaseSession


@asynccontextmanager
async def worker(operator: Operator, tmp: Path) -> AsyncIterator[ReleaseSession]:
    log = tmp / "worker.log"
    with log.open("wb") as stderr:
        child = await asyncio.create_subprocess_exec(
            sys.executable,
            str(Path(__file__).with_name("release_pickup_worker.py")),
            str(tmp),
            env={**os.environ, "DATABASE_URL": operator.dsn, "CONTENT_CACHE_PREFIX": f"{operator.project}:"},
            stdout=asyncio.subprocess.PIPE,
            stdin=asyncio.subprocess.PIPE,
            stderr=stderr,
        )
    initial = ReleaseSession(child, log)
    try:
        yield initial
    finally:
        assert child.stdin is not None
        child.stdin.close()
        try:
            await asyncio.wait_for(child.wait(), 10)
        except TimeoutError:
            child.kill()
            await child.wait()
        assert child.returncode == 0, log.read_text()


async def next_pass(peer: ReleaseSession, command: str = "next") -> dict:
    assert peer.child.stdin is not None
    peer.child.stdin.write(f"{command}\n".encode())
    await peer.child.stdin.drain()
    return await peer.receive()
