"""Execute checked-in SQL against an acceptance database."""

from pathlib import Path

import asyncpg


async def run_migration(conn: asyncpg.Connection | asyncpg.Pool, filename: str) -> None:
    path = Path(__file__).resolve().parents[4] / "scripts/migrations" / filename
    await conn.execute(path.read_text())
