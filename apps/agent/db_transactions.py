"""Transaction scope shared by the agent and the content reseed."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import cast

import asyncpg


@asynccontextmanager
async def write_transaction(
    source: asyncpg.Connection | asyncpg.Pool, *, join_existing: bool = False
) -> AsyncIterator[asyncpg.Connection]:
    """Open a transaction on the supplied connection or acquire one from the pool."""
    if isinstance(source, asyncpg.Pool):
        async with source.acquire() as connection, connection.transaction():
            yield cast(asyncpg.Connection, connection)
    elif join_existing and source.is_in_transaction():
        yield source
    else:
        async with source.transaction():
            yield source
