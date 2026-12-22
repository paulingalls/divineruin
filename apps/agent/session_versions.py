"""Operator metadata captured at session start and summary save."""

import os
from dataclasses import dataclass

import asyncpg
from asyncpg.pool import PoolConnectionProxy

import db


@dataclass(frozen=True)
class SessionVersions:
    content_release_id: int | None = None
    code_version: str = "dev"


async def latest_content_release(conn: asyncpg.Connection | asyncpg.Pool | PoolConnectionProxy) -> int | None:
    return await conn.fetchval("SELECT id FROM content_releases ORDER BY id DESC LIMIT 1")


async def capture() -> SessionVersions:
    release_id = await latest_content_release(await db.get_pool())
    return SessionVersions(release_id, os.getenv("RELEASE_VERSION", "").strip() or "dev")
