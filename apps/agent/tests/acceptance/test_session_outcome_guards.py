# proof-family: sessions
import json
from collections.abc import AsyncIterator
from uuid import uuid4

import pytest
from redis.asyncio import Redis

import db
import session_outcome
from session_outcome import complete, invalidate_departure, resolve_predecessor, startup
from session_versions import SessionVersions
from world_schema import schema_const


@pytest.fixture
async def outcome_slot(reset_db_pool: str) -> AsyncIterator[tuple[Redis, str, str]]:
    redis = await db.get_redis()
    player = uuid4().hex
    key = schema_const("valkey/session_keys.schema.json", "$defs", "outcomeKey") + player
    try:
        yield redis, player, key
    finally:
        await redis.delete(key)
        await (await db.get_pool()).execute("DELETE FROM players WHERE player_id = $1", player)


async def stored_record(redis: Redis, key: str) -> dict:
    raw = await redis.get(key)
    assert raw is not None
    return json.loads(raw)


@pytest.mark.parametrize(
    ("row", "path"),
    [
        ({"session_id": "old", "state": "done"}, "state"),
        ({"session_id": " ", "state": "saved"}, "session_id"),
        ({"session_id": "old", "state": "saved", "extra": True}, "extra"),
        ({"state": "saved"}, "session_id"),
        ({"session_id": "old"}, "state"),
        ({"session_id": 7, "state": "saved"}, "session_id"),
    ],
)
async def test_predecessor_refuses_invalid_record(outcome_slot: tuple[Redis, str, str], row: dict, path: str) -> None:
    redis, player, key = outcome_slot
    raw = json.dumps(row)
    await redis.set(key, raw, ex=60)
    with pytest.raises(ValueError, match=rf"valkey/session_keys\.schema\.json: {player}: /{path}:"):
        await resolve_predecessor(player)
    assert await redis.get(key) == raw


async def test_predecessor_revalidates_poll_results(
    outcome_slot: tuple[Redis, str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    redis, player, key = outcome_slot
    async with startup(player, "room", SessionVersions()) as (session, _, _):
        malformed = json.dumps({"session_id": session, "state": "live", "extra": True})
        real_get = redis.get

        async def corrupt_after_read(name: str) -> bytes | str | None:
            monkeypatch.setattr(redis, "get", real_get)
            observed = await real_get(name)
            await redis.set(key, malformed, keepttl=True)
            return observed

        monkeypatch.setattr(session_outcome, "WAIT_S", 1)
        monkeypatch.setattr(redis, "get", corrupt_after_read)
        with pytest.raises(ValueError, match=rf"valkey/session_keys\.schema\.json: {player}: /extra:"):
            await resolve_predecessor(player)
        assert await redis.get(key) == malformed


async def mutate(player: str, session: str, *, departure: bool, guest: bool = False) -> None:
    if departure:
        await invalidate_departure(player, session, guest_completion=guest)
    else:
        await complete(player, session, "saved", guest_completion=guest)


@pytest.mark.parametrize("departure", [False, True], ids=["complete", "invalidate"])
@pytest.mark.parametrize("session", ["current", "stale"])
async def test_mutation_refuses_invalid_stored_record(
    outcome_slot: tuple[Redis, str, str], departure: bool, session: str
) -> None:
    redis, player, key = outcome_slot
    raw = '{"session_id":"current","state":"live","extra":true}'
    await redis.set(key, raw, ex=60)
    expiry = await redis.pexpiretime(key)
    with pytest.raises(ValueError, match=rf"valkey/session_keys\.schema\.json: {player}: /extra:"):
        await mutate(player, session, departure=departure)
    assert await redis.get(key) == raw
    assert await redis.pexpiretime(key) == expiry


async def test_completion_refuses_invalid_proposed_record(outcome_slot: tuple[Redis, str, str]) -> None:
    redis, player, key = outcome_slot
    async with startup(player, "room", SessionVersions()) as (session, _, _):
        assert session is not None
        before = await redis.get(key)
        with pytest.raises(ValueError, match=rf"valkey/session_keys\.schema\.json: {player}: /state:"):
            await complete(player, session, "done")  # type: ignore[arg-type]
        assert await redis.get(key) == before


@pytest.mark.parametrize(("guest", "rollback_state"), [(False, "live"), (True, "failed")])
async def test_live_completion_and_departure_keep_expiry(
    outcome_slot: tuple[Redis, str, str], guest: bool, rollback_state: str
) -> None:
    redis, player, key = outcome_slot
    async with startup(player, "room", SessionVersions()) as (session, _, _):
        assert session is not None
        await redis.expire(key, 60)
        expiry = await redis.pexpiretime(key)
        await mutate(player, session, departure=False, guest=guest)
        assert await stored_record(redis, key) == {"session_id": session, "state": "saved"}
        assert await redis.pexpiretime(key) == expiry
        await mutate(player, session, departure=True, guest=guest)
        assert await stored_record(redis, key) == {"session_id": session, "state": rollback_state}
        assert await redis.pexpiretime(key) == expiry


@pytest.mark.parametrize("previous", [None, "saved"])
async def test_only_guest_completion_can_create_or_replace_terminal_outcome(
    outcome_slot: tuple[Redis, str, str], previous: str | None
) -> None:
    redis, player, key = outcome_slot
    if previous is not None:
        async with startup(player, "room", SessionVersions()) as (session, _, _):
            assert session is not None
            await complete(player, session, "saved")
        await redis.expire(key, 60)
    else:
        session = "guest-session"
    before = await redis.get(key)
    expiry = await redis.pexpiretime(key)
    await complete(player, session, "failed")
    assert await redis.get(key) == before
    assert await redis.pexpiretime(key) == expiry
    await complete(player, session, "failed", guest_completion=True)
    assert await stored_record(redis, key) == {"session_id": session, "state": "failed"}
    assert 7100 < await redis.ttl(key) <= 7200


@pytest.mark.parametrize("departure", [False, True], ids=["complete", "invalidate"])
async def test_new_registration_survives_stale_guest_mutation(
    outcome_slot: tuple[Redis, str, str], monkeypatch: pytest.MonkeyPatch, departure: bool
) -> None:
    redis, player, key = outcome_slot
    async with startup(player, "room", SessionVersions()) as (old, _, _):
        assert old is not None
        await complete(player, old, "saved")

    real_eval = redis.eval
    new_record, expiry = None, None

    async def register_before_eval(script: str, numkeys: int, *args: str | int | bytes) -> object:
        nonlocal new_record, expiry
        monkeypatch.setattr(redis, "eval", real_eval)
        async with startup(player, "room", SessionVersions()) as (new, _, _):
            assert new != old
            new_record = await redis.get(key)
            expiry = await redis.pexpiretime(key)
        return await real_eval(script, numkeys, *args)

    monkeypatch.setattr(redis, "eval", register_before_eval)
    await mutate(player, old, departure=departure, guest=True)
    assert new_record is not None
    assert await redis.get(key) == new_record
    assert await redis.pexpiretime(key) == expiry


@pytest.mark.parametrize("departure", [False, True], ids=["complete", "invalidate"])
async def test_changed_bytes_are_revalidated_on_retry(
    outcome_slot: tuple[Redis, str, str], monkeypatch: pytest.MonkeyPatch, departure: bool
) -> None:
    redis, player, key = outcome_slot
    async with startup(player, "room", SessionVersions()) as (session, _, _):
        assert session is not None
        malformed = json.dumps({"session_id": session, "state": "live", "extra": True})
        real_eval = redis.eval

        async def corrupt_before_eval(script: str, numkeys: int, *args: str | int | bytes) -> object:
            monkeypatch.setattr(redis, "eval", real_eval)
            await redis.set(key, malformed, keepttl=True)
            return await real_eval(script, numkeys, *args)

        monkeypatch.setattr(redis, "eval", corrupt_before_eval)
        expiry = await redis.pexpiretime(key)
        with pytest.raises(ValueError, match=rf"valkey/session_keys\.schema\.json: {player}: /extra:"):
            await mutate(player, session, departure=departure)
        assert await redis.get(key) == malformed
        assert await redis.pexpiretime(key) == expiry


async def test_expiry_during_completion_does_not_resurrect_outcome(
    outcome_slot: tuple[Redis, str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    redis, player, key = outcome_slot
    async with startup(player, "room", SessionVersions()) as (session, _, _):
        assert session is not None
        real_eval = redis.eval

        async def expire_before_eval(script: str, numkeys: int, *args: str | int | bytes) -> object:
            monkeypatch.setattr(redis, "eval", real_eval)
            await redis.pexpire(key, 0)
            return await real_eval(script, numkeys, *args)

        monkeypatch.setattr(redis, "eval", expire_before_eval)
        await complete(player, session, "saved")
        assert await redis.get(key) is None


async def test_registration_refuses_an_outcome_registered_after_its_read(
    outcome_slot: tuple[Redis, str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    redis, player, key = outcome_slot
    real_eval = redis.eval
    winner = None

    async def register_before_eval(script: str, numkeys: int, *args: str | int | bytes) -> object:
        nonlocal winner
        monkeypatch.setattr(redis, "eval", real_eval)
        async with startup(player, "room", SessionVersions()) as (winner, _, _):
            return await real_eval(script, numkeys, *args)

    monkeypatch.setattr(redis, "eval", register_before_eval)
    with pytest.raises(RuntimeError, match=f"Session outcome owner changed during startup for {player}"):
        async with startup(player, "room", SessionVersions()):
            pytest.fail("The stale registration started a session")
    assert winner is not None
    assert await stored_record(redis, key) == {"session_id": winner, "state": "live"}


async def test_absent_outcome_cannot_be_invalidated(outcome_slot: tuple[Redis, str, str]) -> None:
    redis, player, key = outcome_slot
    await invalidate_departure(player, "old", guest_completion=True)
    assert await redis.get(key) is None
