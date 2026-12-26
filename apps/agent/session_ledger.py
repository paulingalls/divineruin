"""PostgreSQL session lifetime and member intervals."""

import logging
from datetime import datetime, timedelta
from typing import Literal

import asyncpg

import db
import play_fights
from db_transactions import write_transaction
from release_pin import latest_content_release
from session_versions import SessionVersions

logger = logging.getLogger("divineruin.session_ledger")

LiveEndReason = Literal[
    "player_leave", "idle", "cap", "disconnect", "startup_failed", "takeover", "job_shutdown", "error"
]
EndReason = LiveEndReason | Literal["lost"]
STALE_AFTER = timedelta(seconds=120)


async def register(pool: asyncpg.Pool, session_id: str, player_id: str, versions: SessionVersions) -> None:
    async with write_transaction(pool) as conn:
        pack = await conn.fetchval("SELECT data->>'title' FROM prompt_world WHERE id = 'prompt_world'")
        if not pack or not pack.strip():
            raise RuntimeError("Session registration requires prompt_world.title")
        await conn.execute(
            "INSERT INTO players (player_id, data) VALUES ($1, '{}') ON CONFLICT (player_id) DO NOTHING", player_id
        )
        started = await conn.fetchval(
            """
            INSERT INTO sessions (
                session_id, host_player_id, pack, started_at, last_alive_at, content_release_start_id, code_version
            ) VALUES ($1, $2, $3, statement_timestamp(), statement_timestamp(), $4, $5)
            RETURNING started_at
            """,
            session_id,
            player_id,
            pack,
            versions.content_release_id,
            versions.code_version,
        )
        await conn.execute(
            "INSERT INTO session_members (session_id, player_id, joined_at) VALUES ($1, $2, $3)",
            session_id,
            player_id,
            started,
        )


async def _lock_open(conn: asyncpg.Connection, session_id: str) -> asyncpg.Record | None:
    # Ledger inserts take KEY SHARE on this row through their foreign key. FOR UPDATE would block them
    # while they hold the fighters that close needs next.
    return await conn.fetchrow(
        "SELECT last_alive_at FROM sessions WHERE session_id = $1 AND ended_at IS NULL FOR NO KEY UPDATE", session_id
    )


async def renew(pool: asyncpg.Pool, session_id: str) -> bool:
    async with write_transaction(pool) as conn:
        if await _lock_open(conn, session_id) is None:
            return False
        await conn.execute("UPDATE sessions SET last_alive_at = clock_timestamp() WHERE session_id = $1", session_id)
        return True


async def record_membership(pool: asyncpg.Pool, session_id: str, player_id: str, *, joining: bool) -> None:
    async with write_transaction(pool) as conn:
        if await _lock_open(conn, session_id) is None:
            logger.error("Cannot record membership for inactive session %s (player %s)", session_id, player_id)
            return
        changed_at = await conn.fetchval(
            "UPDATE sessions SET last_alive_at = clock_timestamp() WHERE session_id = $1 RETURNING last_alive_at",
            session_id,
        )
        if joining:
            # A failed departure write can leave the prior interval open.
            await conn.execute(
                """
                INSERT INTO session_members (session_id, player_id, joined_at) VALUES ($1, $2, $3)
                ON CONFLICT (session_id, player_id) WHERE left_at IS NULL DO NOTHING
                """,
                session_id,
                player_id,
                changed_at,
            )
        else:
            result = await conn.execute(
                "UPDATE session_members SET left_at = $3 WHERE session_id = $1 AND player_id = $2 AND left_at IS NULL",
                session_id,
                player_id,
                changed_at,
            )
            if result != "UPDATE 1":
                raise RuntimeError(f"Session {session_id} has no open interval for departed player {player_id}")


async def close(
    pool: asyncpg.Pool, session_id: str, reason: EndReason, *, stale_before: datetime | None = None
) -> asyncpg.Record | None:
    async with write_transaction(pool) as conn:
        row = await _lock_open(conn, session_id)
        if row is None:
            return None
        if stale_before is None:
            ended_at = await conn.fetchval("SELECT clock_timestamp()")
        else:
            ended_at = row["last_alive_at"]
            if ended_at >= stale_before:
                return None
        await play_fights.interrupt(conn, session_id)
        release = await latest_content_release(conn, at=ended_at)
        closed = await conn.fetchrow(
            """
            UPDATE sessions SET ended_at = $2, end_reason = $3, content_release_end_id = $4
            WHERE session_id = $1
            RETURNING *
            """,
            session_id,
            ended_at,
            reason,
            release,
        )
        await conn.execute(
            "UPDATE session_members SET left_at = $2 WHERE session_id = $1 AND left_at IS NULL",
            session_id,
            ended_at,
        )
        return closed


async def close_lost() -> None:
    pool = await db.get_pool()
    cutoff = await pool.fetchval("SELECT clock_timestamp() - $1::interval", STALE_AFTER)
    candidates = await pool.fetch(
        "SELECT session_id FROM sessions WHERE ended_at IS NULL AND last_alive_at < $1 ORDER BY last_alive_at, session_id",
        cutoff,
    )
    failures = []
    for row in candidates:
        session_id = row["session_id"]
        try:
            await close(pool, session_id, "lost", stale_before=cutoff)
        except Exception as error:
            logger.exception("Failed to close lost session %s", session_id)
            failures.append(error)
    if failures:
        raise ExceptionGroup("Lost session closure failed", failures)
