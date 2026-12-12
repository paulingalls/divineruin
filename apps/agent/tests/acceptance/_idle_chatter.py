from ctypes import c_int32
from datetime import UTC, datetime
from uuid import uuid4


def idle_chatter_index(player_id: str, hour: int, total_len: int) -> int:
    # Match companion_chatter.ts's hash and catchup.ts's companion-then-ambient
    # pool order so HTTP cases can target one pool across an hour change.
    hashed = hour
    for character in player_id:
        hashed = c_int32(hashed * 31 + ord(character)).value
    return abs(hashed) % total_len


def player_id_for_companion_chatter(companion_len: int, total_len: int, *, companion: bool) -> str:
    hour = datetime.now(UTC).hour
    for _ in range(1000):
        player_id = f"episode-{uuid4().hex}"
        if all(
            (idle_chatter_index(player_id, request_hour, total_len) < companion_len) == companion
            for request_hour in (hour, (hour + 1) % 24)
        ):
            return player_id
    raise AssertionError("Could not select the requested idle pool for both request hours")
