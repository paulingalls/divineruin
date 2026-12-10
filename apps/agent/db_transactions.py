"""Transaction scope shared by the agent and the content reseed."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import cast

import asyncpg


@asynccontextmanager
async def write_transaction(source: asyncpg.Connection | asyncpg.Pool) -> AsyncIterator[asyncpg.Connection]:
    """Open a transaction on the supplied connection or acquire one from the pool."""
    if isinstance(source, asyncpg.Pool):
        async with source.acquire() as connection, connection.transaction():
            yield cast(asyncpg.Connection, connection)
    else:
        async with source.transaction():
            yield source
