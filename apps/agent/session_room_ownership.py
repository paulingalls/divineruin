"""Atomic primary handoff shares the server's room-transition fencing protocol."""

import asyncio

import db
from world_schema import schema_const

_SCHEMA = "valkey/session_keys.schema.json"
_PLAYER_PREFIX = schema_const(_SCHEMA, "$defs", "playerKey")
_OWNER_PREFIX = schema_const(_SCHEMA, "$defs", "ownerKey")
_MARKER_PREFIX = schema_const(_SCHEMA, "$defs", "markerKey")
_PLAYER_LOCK_PREFIX = schema_const(_SCHEMA, "$defs", "playerLock")
_ROOM_LOCK_PREFIX = schema_const(_SCHEMA, "$defs", "roomLock")

OWNERSHIP_SECONDS = 7200

# Server transitions hold player and room leases across LiveKit RPCs. This entire
# handoff fits in one command, so checking those leases also fences our writes.
_TRANSFER = """
for i = 5, 7 do
    if redis.call('EXISTS', KEYS[i]) == 1 then return 0 end
end
local old = redis.call('GET', KEYS[1])
local successor = redis.call('GET', KEYS[2])
local owner = redis.call('GET', KEYS[3])
local dispatched = redis.call('GET', KEYS[4])
-- Direct dev-server dispatches have no server-owned room records.
if not old and not successor and not owner and not dispatched then return 1 end
if old ~= ARGV[1] or owner ~= ARGV[2] or dispatched ~= ARGV[2]
    or (successor and successor ~= ARGV[1]) then return -1 end
redis.call('DEL', KEYS[1])
redis.call('SET', KEYS[2], ARGV[1], 'EX', ARGV[4])
redis.call('SET', KEYS[3], ARGV[3], 'EX', ARGV[4])
redis.call('SET', KEYS[4], ARGV[3], 'EX', ARGV[4])
return 1
"""


async def transfer_room(room: str, departed: str, successor: str) -> None:
    redis = await db.get_redis()
    keys = [
        _PLAYER_PREFIX + departed,
        _PLAYER_PREFIX + successor,
        _OWNER_PREFIX + room,
        _MARKER_PREFIX + room,
        _PLAYER_LOCK_PREFIX + departed,
        _PLAYER_LOCK_PREFIX + successor,
        _ROOM_LOCK_PREFIX + room,
    ]
    async with asyncio.timeout(35):
        while True:
            result = await redis.eval(_TRANSFER, len(keys), *keys, room, departed, successor, OWNERSHIP_SECONDS)
            if result == 1:
                return
            if result != 0:
                raise RuntimeError(f"Room ownership changed before primary handoff in {room}")
            await asyncio.sleep(0.025)


def _mapped_to_another_room(mapped: bytes | str | None, room: str) -> bool:
    if isinstance(mapped, bytes):
        mapped = mapped.decode()
    return mapped is not None and mapped != room


async def taken_over(player_id: str, room: str) -> bool:
    redis = await db.get_redis()
    return _mapped_to_another_room(await redis.get(_PLAYER_PREFIX + player_id), room)


async def replaced_room(player_id: str, room: str) -> bool:
    """Only a newer player mapping establishes takeover, after any deletion fence settles."""
    redis = await db.get_redis()
    async with asyncio.timeout(20):
        while True:
            mapped, room_lock = await redis.mget(_PLAYER_PREFIX + player_id, _ROOM_LOCK_PREFIX + room)
            if room_lock is None:
                return _mapped_to_another_room(mapped, room)
            await asyncio.sleep(0.05)
