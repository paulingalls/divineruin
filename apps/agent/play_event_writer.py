"""Write session observations without awaiting them in gameplay."""

import asyncio
import logging
from collections import deque

import asyncpg

import play_events

logger = logging.getLogger("divineruin.play_event_writer")

WRITE_TIMEOUT_SECONDS = 5.0
DRAIN_TIMEOUT_SECONDS = 2.0


class PlayEventWriter:
    def __init__(self, pool: asyncpg.Pool, session_id: str) -> None:
        self._pool = pool
        self._session_id = session_id
        self._pending: deque[tuple[str, str, dict]] = deque()
        self._worker: asyncio.Task[None] | None = None
        self._closed = False
        self._writing = False

    def submit(self, player_id: str, kind: str, data: dict) -> None:
        if self._closed:
            logger.error("Dropped late %s event for session %s", kind, self._session_id)
            return
        self._pending.append((player_id, kind, data))
        if self._worker is None or self._worker.done():
            self._worker = asyncio.create_task(self._write_pending())

    async def _write_pending(self) -> None:
        while self._pending:
            player_id, kind, data = self._pending.popleft()
            self._writing = True
            try:
                async with asyncio.timeout(WRITE_TIMEOUT_SECONDS):
                    async with self._pool.acquire(timeout=WRITE_TIMEOUT_SECONDS) as conn:
                        try:
                            await play_events.append_for_session(conn, self._session_id, player_id, kind, data)
                            self._writing = False
                        except asyncio.CancelledError:
                            # A stalled connection must not spend the drain budget on a pool reset.
                            conn.terminate()
                            raise
            except Exception as error:
                logger.error(
                    "Failed to write %s event for session %s (%s)", kind, self._session_id, type(error).__name__
                )
            finally:
                self._writing = False

    async def close(self) -> None:
        self._closed = True
        if self._worker is None:
            return
        try:
            await asyncio.wait({self._worker}, timeout=DRAIN_TIMEOUT_SECONDS)
        finally:
            if not self._worker.done():
                self._worker.cancel()
                dropped = len(self._pending) + self._writing
                if dropped:
                    logger.error("Dropped %d pending play events for session %s", dropped, self._session_id)
                    self._pending.clear()
                await asyncio.gather(self._worker, return_exceptions=True)
