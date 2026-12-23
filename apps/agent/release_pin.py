"""Keep a session's catalog snapshot leased independently of its query pool."""

import asyncio
import logging
from collections.abc import Awaitable, Callable

import asyncpg

logger = logging.getLogger("divineruin.db")
Connect = Callable[[], Awaitable[asyncpg.Connection]]


async def take_snapshot(conn: asyncpg.Connection, release_id: int) -> str:
    schema = await conn.fetchval("SELECT public.hold_content_snapshot($1)", release_id)
    return str(schema)


class ReleasePin:
    def __init__(
        self,
        release_id: int,
        conn: asyncpg.Connection,
        connect: Connect,
        on_failure: Callable[[str], None] | None,
    ) -> None:
        self.release_id = release_id
        self._conn = conn
        self._connect = connect
        self._on_failure = on_failure
        self._recovery: asyncio.Task[None] | None = None
        self._closing = False
        self._failure: Exception | None = None
        if conn.is_closed():
            self._lost(conn)
        else:
            conn.add_termination_listener(self._lost)

    def check(self, *, require_lease: bool = False) -> None:
        if self._failure is not None:
            raise self._failure
        if require_lease and self._conn.is_closed():
            raise RuntimeError(f"Lost the lease for content release {self.release_id}")

    def _lost(self, conn: asyncpg.Connection) -> None:
        if not self._closing and conn is self._conn:
            self._recovery = asyncio.create_task(self._recover())

    async def _recover(self) -> None:
        while not self._closing:
            conn = None
            try:
                conn = await self._connect()
                async with conn.transaction():
                    await conn.execute("SELECT public.content_release_gate(false)")
                    await take_snapshot(conn, self.release_id)
                conn.add_termination_listener(self._lost)
                self._conn = conn
                return
            except (
                OSError,
                asyncpg.PostgresConnectionError,
                asyncpg.CannotConnectNowError,
                asyncpg.TooManyConnectionsError,
                asyncpg.AdminShutdownError,
            ):
                logger.warning("Retrying the lock for content release %s", self.release_id)
            except Exception as error:
                self._failure = error
                logger.exception("Content release %s could not be pinned again", self.release_id)
                if self._on_failure is not None:
                    self._on_failure(str(error))
                return
            finally:
                if conn is not None and conn is not self._conn:
                    conn.terminate()
            await asyncio.sleep(0.25)

    async def close(self) -> None:
        self._closing = True
        if self._recovery is not None:
            self._recovery.cancel()
            await asyncio.gather(self._recovery, return_exceptions=True)
        await self._conn.close()
