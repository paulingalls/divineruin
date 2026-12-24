"""Database and Redis connection layer with cached entity queries."""

from __future__ import annotations

import asyncio
import json
import logging
import os
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from functools import partial

import asyncpg
import redis.asyncio as aioredis

import npcs
from asset_utils import slug_asset_url
from companion_profiles import get_companion_profile
from companion_refusal import assigned_companion_id
from db_transactions import write_transaction
from release_pin import DM_RELEASE_LEASE, ReleasePin, take_snapshot
from release_pin import latest_content_release as fetch_latest_content_release

logger = logging.getLogger("divineruin.db")

CACHE_TTL = 300  # 5 minutes

_pool: asyncpg.Pool | None = None
_pool_lock = asyncio.Lock()
_content_handle: ContentHandle | None = None
_redis: aioredis.Redis | None = None
_redis_lock = asyncio.Lock()

_CONNECT_ATTEMPTS = 3
_CONNECT_BACKOFF_SECONDS = 0.25  # linear: 0.25s, then 0.5s
# Per-ATTEMPT connect timeout. asyncpg's own default is 60s, which retrying would
# have turned into a 3x180s worst case for a black-holed (dropped, not refused) TCP
# connect — while the warm-up attempt holds _pool_lock and every get_pool() caller
# queues behind it. 3 x 20s keeps the total at the pre-retry 60s.
_CONNECT_TIMEOUT_SECONDS = 20

_TRANSIENT_CONNECT_ERRORS = (
    OSError,  # includes ConnectionError — the "rejected SSL upgrade" case
    asyncpg.CannotConnectNowError,  # server still starting up
    asyncpg.TooManyConnectionsError,  # momentary connection-slot exhaustion
)


async def _connect_with_retry(*args: object, **kwargs: object) -> asyncpg.Connection:
    """Connect hook for asyncpg's pool with bounded retry on transient setup errors.

    Passed as create_pool(connect=...) so every connection the pool opens routes
    through the retry: the min_size warm-up AND each later acquire-time
    connection (asyncpg's Pool._get_new_connection always calls this hook).
    Retrying around the create_pool() call instead would only cover startup.

    Each attempt is bounded by _CONNECT_TIMEOUT_SECONDS (setdefault, so an explicit
    caller timeout still wins) — without it, retrying would multiply asyncpg's 60s
    default into a 180s hang on a black-holed connect.
    """
    for attempt in range(_CONNECT_ATTEMPTS):
        try:
            kwargs.setdefault("timeout", _CONNECT_TIMEOUT_SECONDS)
            return await asyncpg.connect(*args, **kwargs)
        except _TRANSIENT_CONNECT_ERRORS as e:
            if attempt >= _CONNECT_ATTEMPTS - 1:
                raise
            logger.warning(
                "Transient DB connect error on attempt %d/%d: %s",
                attempt + 1,
                _CONNECT_ATTEMPTS,
                e,
            )
            await asyncio.sleep(_CONNECT_BACKOFF_SECONDS * (attempt + 1))
    raise AssertionError("unreachable")


def _database_url() -> str:
    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        raise RuntimeError("DATABASE_URL is not set")
    return database_url


async def _open_pool(database_url: str, schema: str | None = None) -> asyncpg.Pool:
    settings = {"search_path": f"{schema},public"} if schema is not None else None
    return await asyncpg.create_pool(
        database_url,
        min_size=2,
        max_size=5,
        connect=_connect_with_retry,
        server_settings=settings,
    )


class ContentHandle:
    def __init__(self, pool: asyncpg.Pool, pin: ReleasePin | None, *, require_lease: bool = False) -> None:
        self.pool = pool
        self.pin = pin
        self.require_lease = require_lease

    @property
    def release_id(self) -> int | None:
        return self.pin.release_id if self.pin is not None else None

    def check(self) -> None:
        if self.pin is not None:
            self.pin.check(require_lease=self.require_lease)

    async def close(self) -> None:
        try:
            await self.pool.close()
        except asyncio.CancelledError:
            self.pool.terminate()
            raise
        finally:
            if self.pin is not None:
                await self.pin.close()


async def latest_content_release() -> int | None:
    conn = await asyncpg.connect(_database_url(), server_settings={"search_path": "public"})
    try:
        return await fetch_latest_content_release(conn)
    finally:
        await conn.close()


async def open_content_handle(expected: int | None = None) -> ContentHandle:
    handle = await _admit_content_handle(expected=expected, require_lease=True)
    if handle is not None:
        return handle
    return ContentHandle(await _open_pool(_database_url(), "public"), None)


async def _admit_content_handle(
    *,
    expected: int | None = None,
    require_lease: bool = False,
    application_name: str = "",
    on_failure: Callable[[str], None] | None = None,
) -> ContentHandle | None:
    database_url = _database_url()
    connect = partial(
        _connect_with_retry,
        database_url,
        server_settings={"search_path": "public", "application_name": application_name},
    )
    conn = await connect()
    retained = False
    try:
        async with conn.transaction():
            await conn.execute("SELECT public.content_release_gate(false)")
            release_id = (
                expected if expected is not None else await conn.fetchval("SELECT public.admit_content_release()")
            )
            if release_id is None:
                return None
            schema = await take_snapshot(conn, release_id)
        pool = await _open_pool(database_url, schema)
        pin = ReleasePin(release_id, conn, connect, on_failure)
        retained = True
        return ContentHandle(pool, pin, require_lease=require_lease)
    finally:
        if not retained:
            await conn.close()


def use_content_handle(handle: ContentHandle | None) -> None:
    global _content_handle
    _content_handle = handle


async def pin_content_release(on_failure: Callable[[str], None] | None = None) -> int | None:
    async with _pool_lock:
        if _content_handle is not None:
            _content_handle.check()
            return _content_handle.release_id
        handle = await _admit_content_handle(application_name=DM_RELEASE_LEASE, on_failure=on_failure)
        if handle is None:
            return None
        if _pool is not None:
            await handle.close()
            raise RuntimeError(f"Content release {handle.release_id} must be pinned before opening the database pool")
        use_content_handle(handle)
        return handle.release_id


async def get_pool() -> asyncpg.Pool:
    global _pool
    if _content_handle is not None:
        _content_handle.check()
        return _content_handle.pool
    if _pool is not None:
        return _pool
    async with _pool_lock:
        if _pool is None:
            _pool = await _open_pool(_database_url())
        return _pool


async def get_redis() -> aioredis.Redis:
    global _redis
    if _redis is not None:
        return _redis
    async with _redis_lock:
        if _redis is None:
            redis_url = os.environ.get("REDIS_URL")
            if not redis_url:
                raise RuntimeError("REDIS_URL is not set")
            _redis = aioredis.from_url(
                redis_url,
                decode_responses=True,
            )
        return _redis


async def close_all() -> None:
    global _pool, _redis
    async with _pool_lock:
        try:
            if _pool is not None:
                await _pool.close()
        finally:
            _pool = None
            handle = _content_handle
            use_content_handle(None)
            if handle is not None:
                await handle.close()
    if _redis is not None:
        await _redis.aclose()
        _redis = None


@asynccontextmanager
async def transaction() -> AsyncIterator[asyncpg.Connection]:
    """Acquire a pooled connection and open a transaction.

    All reads/writes using the yielded connection share a single transaction.
    Commits on clean exit, rolls back on exception.
    """
    async with write_transaction(await get_pool()) as conn:
        yield conn


DESYNCED_REPLY_LOG = "Redis GET %s answered %r, not a string: discarding the desynced client (pool %r, loop %#x)"


def pinned_content_release() -> int | None:
    if _content_handle is not None:
        _content_handle.check()
        return _content_handle.release_id
    return None


def pinned_media_release() -> dict[str, str]:
    release_id = pinned_content_release()
    return {"release_id": str(release_id)} if release_id is not None else {}


def content_cache_key(key: str) -> str:
    prefix = os.environ.get("CONTENT_CACHE_PREFIX", "")
    if (release_id := pinned_content_release()) is not None:
        prefix += f"r{release_id}:"
    return prefix + key


async def _cache_get(key: str) -> str | None:
    key = content_cache_key(key)
    try:
        r = await get_redis()
        value = await r.get(key)
    except Exception:
        logger.warning("Redis read failed for key %s, falling through to DB", key)
        return None
    if value is None or isinstance(value, str):
        return value
    await _discard_desynced_redis(r, key, value)
    return None


async def _discard_desynced_redis(r: aioredis.Redis, key: str, reply: object) -> None:
    """Drop a client whose GET was answered with a non-string.

    A GET that echoes its own command indicates a TCP self-connect. Other non-string replies
    also leave the connection untrustworthy. A wrong string reply remains undetectable here.
    """
    global _redis
    if reply == ["GET", key]:
        logger.error("Redis GET %s hit a TCP self-connect: echoed %r", key, reply)
    logger.error(DESYNCED_REPLY_LOG, key, reply, r.connection_pool, id(asyncio.get_running_loop()))
    if _redis is r:
        _redis = None
    try:
        await r.connection_pool.disconnect()
    except Exception:
        logger.exception("Disconnecting the desynced Redis pool failed")


async def _cache_set(key: str, value: str) -> None:
    key = content_cache_key(key)
    try:
        r = await get_redis()
        await r.set(key, value, ex=CACHE_TTL)
    except Exception:
        logger.warning("Redis write failed for key %s", key)


# --- State mutations ---


def extract_exit_connections(exits: dict) -> list[str]:
    """Extract destination IDs from a location's exits dict."""
    return [exit_data["destination"] for exit_data in exits.values()]


def resolve_player_companion_id(player: dict | None) -> str | None:
    """Keep the rest of session_init available when a player's assignment is unusable."""
    if player is None or not (archetype := player.get("class")):
        return None
    try:
        return assigned_companion_id(player)
    except ValueError:
        logger.warning("Invalid companion stamp for archetype %r; session_init omits the companion", archetype)
        return None


def _build_portraits(companion_id: str | None) -> dict:
    """Build the portraits payload for session_init, keyed on the player's assigned companion.

    Takes the already-resolved id rather than the player row so the payload's `companion` block
    and its portrait can never name two different companions.

    A companion with no authored portrait yields an explicit None. The client must clear its
    portrait store on that null so the previous companion's face cannot survive a player change.
    """
    npc_portraits = {
        npc["voice_id"]: {
            "name": npc["name"],
            "url": slug_asset_url(npc["portrait"]),
        }
        for npc in npcs.all_npcs()
        if "portrait" in npc
    }
    companion_portrait = None
    if companion_id is not None:
        portrait = get_companion_profile(companion_id).portrait
        if portrait is not None:
            companion_portrait = {
                "primary": slug_asset_url(portrait.primary),
                "alert": slug_asset_url(portrait.alert),
            }
    return {
        "npcs": npc_portraits,
        "companion": companion_portrait,
    }


async def fetch_catalog(query: str) -> dict[str, dict]:
    """Fetch catalog rows from a fixed SQL query that projects id and data."""
    pool = await get_pool()
    rows = await pool.fetch(query)
    return {row["id"]: json.loads(row["data"]) for row in rows}
