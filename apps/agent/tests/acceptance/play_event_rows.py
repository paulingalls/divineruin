"""Queries over committed ledger rows at acceptance boundaries."""

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from decimal import Decimal
from unittest.mock import patch
from uuid import uuid4

import asyncpg

import session_ledger
from session_data import SessionData
from session_lifetime import SessionLifetime
from session_versions import SessionVersions
from world_schema import validate_world_row


async def ledger_rows(pool: asyncpg.Pool, player_id: str, kind: str) -> list[tuple[str | None, dict]]:
    rows = await pool.fetch(
        "SELECT session_id, data FROM play_events WHERE player_id=$1 AND kind=$2 ORDER BY id", player_id, kind
    )
    result = []
    for row in rows:
        data = json.loads(row["data"], parse_float=Decimal)
        validate_world_row("play_event", "play_events", player_id, {"kind": kind, "data": data})
        result.append((row["session_id"], data))
    return result


@asynccontextmanager
async def registered_ledger_session(pool: asyncpg.Pool, session: SessionData, *guests: str) -> AsyncIterator[str]:
    session_id = session.session_id
    await session_ledger.register(pool, session_id, session.primary_player_id, SessionVersions())
    lifetime = SessionLifetime(pool, session_id)
    previous = session.lifetime
    session.lifetime = lifetime
    try:
        for guest in guests:
            await lifetime.member_joined(guest)
        yield session_id
    finally:
        session.lifetime = previous
        await lifetime.close("job_shutdown")


async def assert_death_event(
    pool: asyncpg.Pool,
    player_id: str,
    level: int,
    location: str,
    *,
    session_id: str | None = None,
    encounter: str | None = None,
    combat: str | None = None,
    waived: bool = False,
) -> None:
    assert await ledger_rows(pool, player_id, "death") == [
        (
            session_id,
            {
                "encounter_id": encounter,
                "combat_id": combat,
                "location_id": location,
                "level": level,
                "cost_waived": waived,
            },
        )
    ]


@asynccontextmanager
async def refuse_ledger_insert(pool: asyncpg.Pool, player_id: str, kind: str) -> AsyncIterator[str]:
    # Parallel workers share one database, so each refusal needs its own constraint.
    constraint = f"injected_ledger_refusal_{uuid4().hex}"
    if kind == "fight_members":
        table = "fight_members"
        predicate = await pool.fetchval("SELECT format('player_id <> %L', $1::text)", player_id)
    else:
        table = "play_events"
        predicate = await pool.fetchval(
            "SELECT format('player_id <> %L OR kind <> %L', $1::text, $2::text)", player_id, kind
        )
    await pool.execute(f"ALTER TABLE {table} ADD CONSTRAINT {constraint} CHECK ({predicate}) NOT VALID")
    try:
        yield constraint
    finally:
        await pool.execute(f"ALTER TABLE {table} DROP CONSTRAINT {constraint}")


async def poll_session_closures() -> None:
    import async_worker

    # The worker also runs unrelated background narration that uses a paid provider.
    with patch("async_worker.check_god_whisper_triggers", return_value=0):
        await async_worker.poll_once()
