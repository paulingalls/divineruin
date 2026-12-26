"""Append validated gameplay facts on the mutation's connection."""

import json
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from contextvars import ContextVar
from decimal import Decimal
from functools import wraps
from typing import Concatenate, ParamSpec, Protocol, TypeVar

import asyncpg

from world_schema import validate_world_row

_session_id: ContextVar[str | None] = ContextVar("play_event_session_id", default=None)


class SessionLink(Protocol):
    @property
    def session_id(self) -> str: ...


class SessionOperation(Protocol):
    @property
    def lifetime(self) -> SessionLink | None: ...


@asynccontextmanager
async def bind(lifetime: SessionLink | None) -> AsyncIterator[None]:
    token = _session_id.set(lifetime.session_id if lifetime is not None else None)
    try:
        yield
    finally:
        _session_id.reset(token)


P = ParamSpec("P")
R = TypeVar("R")
S = TypeVar("S", bound=SessionOperation)


def session_operation(
    function: Callable[Concatenate[S, P], Awaitable[R]],
) -> Callable[Concatenate[S, P], Awaitable[R]]:
    @wraps(function)
    async def run(session: S, /, *args: P.args, **kwargs: P.kwargs) -> R:
        async with bind(session.lifetime):
            return await function(session, *args, **kwargs)

    return run


async def append(conn: asyncpg.Connection, player_id: str, kind: str, data: dict) -> None:
    await append_for_session(conn, _session_id.get(), player_id, kind, data)


async def append_for_session(
    conn: asyncpg.Connection | asyncpg.pool.PoolConnectionProxy,
    session_id: str | None,
    player_id: str,
    kind: str,
    data: dict,
) -> None:
    validate_world_row("play_event", "play_events", player_id, {"kind": kind, "data": data})
    # Gold amounts come straight from PostgreSQL numeric. JSON has no Decimal encoder.
    payload = (
        "{"
        + ",".join(
            json.dumps(key) + ":" + (str(value) if isinstance(value, Decimal) else json.dumps(value, allow_nan=False))
            for key, value in data.items()
        )
        + "}"
    )
    await conn.execute(
        "INSERT INTO play_events (session_id, player_id, kind, data) VALUES ($1, $2, $3, $4::jsonb)",
        session_id,
        player_id,
        kind,
        payload,
    )


async def gold(
    conn: asyncpg.Connection,
    player_id: str,
    amount: Decimal | int | float,
    source: str,
    balance: Decimal | int | float,
    *,
    purchase: dict | None = None,
) -> None:
    await append(conn, player_id, "gold", {"source": source, "amount": amount, "balance": balance, **(purchase or {})})


async def lock_location(conn: asyncpg.Connection, player_id: str) -> str | None:
    row = await conn.fetchrow(
        "SELECT data->>'location_id' AS location FROM players WHERE player_id=$1 FOR UPDATE", player_id
    )
    if row is None:
        raise ValueError(f"Missing player {player_id} for location update")
    return row["location"] or None


async def location(conn: asyncpg.Connection, player_id: str, old_location: str | None, new_location: str) -> None:
    if old_location != new_location:
        await append(conn, player_id, "location", {"old_location": old_location, "new_location": new_location})


async def quest(
    conn: asyncpg.Connection, player_id: str, quest_id: str, old_stage: str | None, new_stage: str | None
) -> None:
    await append(conn, player_id, "quest", {"quest_id": quest_id, "old_stage": old_stage, "new_stage": new_stage})
