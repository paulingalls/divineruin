"""Retain liveness until the live session has finished closing."""

import asyncio
import logging

import asyncpg

import session_ledger
from play_event_writer import PlayEventWriter
from session_ledger import LiveEndReason

logger = logging.getLogger("divineruin.session_lifetime")

HEARTBEAT_SECONDS = 30


class SessionLifetime:
    def __init__(self, pool: asyncpg.Pool, session_id: str) -> None:
        self.pool = pool
        self.session_id = session_id
        self.play_event_writer = PlayEventWriter(pool, session_id)
        self.startup_finished = asyncio.Event()
        self.session_running = False
        self.started = False
        self._heartbeat: asyncio.Task[None] | None = None

    def start(self) -> None:
        self._heartbeat = asyncio.create_task(self._renew())

    async def _renew(self) -> None:
        while True:
            await asyncio.sleep(HEARTBEAT_SECONDS)
            try:
                if not await session_ledger.renew(self.pool, self.session_id):
                    logger.error("Cannot renew inactive session %s", self.session_id)
                    return
            except Exception:
                logger.exception("Failed to renew session %s", self.session_id)

    async def close(self, reason: LiveEndReason) -> None:
        try:
            await self.play_event_writer.close()
        finally:
            try:
                await session_ledger.close(self.pool, self.session_id, reason)
            finally:
                if self._heartbeat is not None:
                    self._heartbeat.cancel()
                    await asyncio.gather(self._heartbeat, return_exceptions=True)

    async def member_joined(self, player_id: str) -> None:
        await session_ledger.record_membership(self.pool, self.session_id, player_id, joining=True)

    async def member_left(self, player_id: str) -> None:
        await session_ledger.record_membership(self.pool, self.session_id, player_id, joining=False)
