"""Player-owned session outcomes keep re-entry recaps tied to their producer."""

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Literal, cast
from uuid import uuid4

from redis.asyncio import Redis

import db
import db_quest_queries
import session_ledger
from session_ledger import LiveEndReason
from session_lifetime import SessionLifetime
from session_versions import SessionVersions
from world_schema import schema_const, validate_wire

logger = logging.getLogger("divineruin.session_outcome")

TTL_S = 7200
WAIT_S = 15
State = Literal["saved", "failed"]

_SCHEMA = "valkey/session_keys.schema.json"
_OUTCOME_PREFIX = schema_const(_SCHEMA, "$defs", "outcomeKey")
_PLAYER_PREFIX = schema_const(_SCHEMA, "$defs", "playerKey")

# Preserve absence in the comparison so KEEPTTL cannot recreate an expired record.
_COMPARE_OBSERVED = """
local current = redis.call('GET', KEYS[1])
if current ~= (ARGV[1] == 'present' and ARGV[2]) then return 0 end
"""
# A newer dispatch can take over the player while startup waits on the predecessor.
_REGISTER = (
    """
local room = redis.call('GET', KEYS[2])
if room and room ~= ARGV[5] then return -1 end
"""
    + _COMPARE_OBSERVED
    + """
redis.call('SET', KEYS[1], ARGV[3], 'EX', ARGV[4])
return 1
"""
)
_COMPARE_WRITE = (
    _COMPARE_OBSERVED
    + """
if ARGV[4] == '' then
    redis.call('SET', KEYS[1], ARGV[3], 'KEEPTTL')
else
    redis.call('SET', KEYS[1], ARGV[3], 'EX', ARGV[4])
end
return 1
"""
)


@dataclass
class Predecessor:
    observed: bytes | str | None
    summary: dict | None
    prior_summary: dict | None
    skip_reason: str = ""
    session_id: str = ""
    lifetime: SessionLifetime | None = None


def _validated(player_id: str, record: object) -> dict[str, str]:
    validate_wire(_SCHEMA, record, identity=player_id)
    return cast(dict[str, str], record)


def _decode(player_id: str, raw: bytes | str | None) -> dict[str, str] | None:
    return None if raw is None else _validated(player_id, json.loads(raw))


def _encode(player_id: str, session_id: str, state: str) -> str:
    return json.dumps(_validated(player_id, {"session_id": session_id, "state": state}))


def _observation(raw: bytes | str | None) -> tuple[str, bytes | str]:
    return ("absent", "") if raw is None else ("present", raw)


async def _compare_write(
    redis: Redis, key: str, raw: bytes | str | None, replacement: str, ttl: int | None = None
) -> bool:
    return bool(await redis.eval(_COMPARE_WRITE, 1, key, *_observation(raw), replacement, "" if ttl is None else ttl))


async def resolve_predecessor(player_id: str) -> Predecessor:
    redis = await db.get_redis()
    key = _OUTCOME_PREFIX + player_id
    reason = ""
    predecessor_id = ""
    async with asyncio.timeout(WAIT_S) as deadline:
        raw = await redis.get(key)
        record = _decode(player_id, raw)
        if record is not None:
            predecessor_id = record["session_id"]
        try:
            while record is not None and record["state"] == "live":
                await asyncio.sleep(0.05)
                next_raw = await redis.get(key)
                next_record = _decode(player_id, next_raw)
                if next_record is not None and next_record["session_id"] != predecessor_id:
                    raise RuntimeError(f"Session outcome owner changed during startup for {player_id}")
                raw, record = next_raw, next_record
                if record is None:
                    reason = "predecessor outcome disappeared"
                    break
        except asyncio.CancelledError:
            if not deadline.expired():
                raise
            reason = "predecessor outcome timed out"
    prior = await db_quest_queries.get_last_session_summary(player_id)
    if record is not None and record["state"] == "failed":
        reason = "predecessor failed"
    if predecessor_id and not reason and (prior is None or prior.get("session_id") != predecessor_id):
        reason = "predecessor summary missing or mismatched"
    return Predecessor(raw, None if reason else prior, prior, reason, predecessor_id)


async def complete(player_id: str, session_id: str, state: State, *, guest_completion: bool = False) -> None:
    redis = await db.get_redis()
    key = _OUTCOME_PREFIX + player_id
    while True:
        raw = await redis.get(key)
        record = _decode(player_id, raw)
        if record is not None and record["state"] == "live":
            if record["session_id"] != session_id:
                return
            ttl = None
        elif guest_completion:
            ttl = TTL_S
        else:
            return
        replacement = _encode(player_id, session_id, state)
        if await _compare_write(redis, key, raw, replacement, ttl):
            return


async def invalidate_departure(player_id: str, session_id: str, *, guest_completion: bool) -> None:
    redis = await db.get_redis()
    key = _OUTCOME_PREFIX + player_id
    while True:
        raw = await redis.get(key)
        record = _decode(player_id, raw)
        if record is None or record["session_id"] != session_id:
            return
        replacement = _encode(player_id, session_id, "failed" if guest_completion else "live")
        if await _compare_write(redis, key, raw, replacement):
            return


async def _taken_over(player_id: str, room_name: str) -> bool:
    redis = await db.get_redis()
    room = await redis.get(_PLAYER_PREFIX + player_id)
    if isinstance(room, bytes):
        room = room.decode()
    return room is not None and room != room_name


@asynccontextmanager
async def startup(
    player_id: str, room_name: str, versions: SessionVersions
) -> AsyncIterator[tuple[str, Predecessor] | tuple[None, None]]:
    """Yield (session_id, predecessor), or (None, None) when a newer dispatch took the player over."""
    try:
        predecessor = await resolve_predecessor(player_id)
    except RuntimeError:
        if await _taken_over(player_id, room_name):
            logger.info("Dispatch for %s in %s was taken over while waiting; abandoning", player_id, room_name)
            yield None, None
            return
        raise
    session_id = uuid4().hex
    redis = await db.get_redis()
    registered = await redis.eval(
        _REGISTER,
        2,
        _OUTCOME_PREFIX + player_id,
        _PLAYER_PREFIX + player_id,
        *_observation(predecessor.observed),
        _encode(player_id, session_id, "live"),
        TTL_S,
        room_name,
    )
    if registered == -1:
        logger.info("Dispatch for %s in %s was taken over while waiting; abandoning", player_id, room_name)
        yield None, None
        return
    if not registered:
        raise RuntimeError(f"Session outcome owner changed during startup for {player_id}")
    try:
        pool = await db.get_pool()
        lifetime = SessionLifetime(pool, session_id)
        predecessor.lifetime = lifetime
        # A commit acknowledgement can be interrupted after PostgreSQL has committed the row.
        await session_ledger.register(pool, session_id, player_id, versions)
        lifetime.start()
        yield session_id, predecessor
    except BaseException as exc:
        if isinstance(exc, asyncio.CancelledError) and predecessor.lifetime and predecessor.lifetime.session_running:
            # LiveKit cancels an entrypoint still speaking its greeting at shutdown, then closes the
            # session. That close owns the recap and the reason.
            predecessor.lifetime.started = True
            raise
        try:
            await finalize(player_id, session_id, "failed", predecessor.lifetime, reason="startup_failed")
        except Exception:
            logger.exception("Failed to record interrupted startup for player %s session %s", player_id, session_id)
        raise
    else:
        predecessor.lifetime.started = True
    finally:
        if predecessor.lifetime is not None:
            predecessor.lifetime.startup_finished.set()


async def finalize(
    player_id: str,
    session_id: str,
    state: State | None,
    lifetime: SessionLifetime | None,
    *,
    reason: LiveEndReason,
    takeover_room: str | None = None,
) -> None:
    try:
        if state is not None:
            await complete(player_id, session_id, state)
    finally:
        if lifetime is not None:
            try:
                if takeover_room is not None:
                    from session_room_ownership import replaced_room

                    if await replaced_room(player_id, takeover_room):
                        reason = "takeover"
            except Exception:
                logger.exception("Failed to check takeover of session %s", session_id)
            finally:
                await lifetime.close(reason)


def watch_close(session, sd) -> None:
    sd.outcome_player_id = sd.primary_player_id

    def closed(event):
        from session_end import ensure_session_end

        ensure_session_end(sd, event=event)

    session.on("close", closed)
