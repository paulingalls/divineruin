# proof-family: sessions
"""Session release stamps survive reconnects, departures and summary replacement."""

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Iterator
from functools import partial
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import pytest
from acceptance._livekit_client import aclose_room, register_data_packet_collector
from acceptance._postgres_fixtures import migrated_database
from acceptance._seed_snapshot import default_mode as default_mode
from acceptance._seed_snapshot import production_mode, release_history, seed_content
from acceptance.first_episode_harness import episode, prepare_persisted_player, until
from acceptance.fresh_recap_harness import RecapHarness
from acceptance.session_limits_harness import LimitsHarness
from acceptance.test_leave_summary import end_packet, join, join_end, send, wait_until
from db_reset import reset_db_globals

import db
import db_mutations
from production_preflight import production_preflight

CODE = "session-code-one"
NEXT_CODE = "session-code-two"
LOCATION = "fixture_quay"


@pytest.fixture
def stub_companion_hydrate_io() -> Iterator[None]:
    yield


@pytest.fixture(scope="module")
def release_database(postgres_container: str) -> Iterator[str]:
    with migrated_database(postgres_container) as dsn:
        yield dsn


@pytest.fixture
async def release_db(release_database: str, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[str]:
    monkeypatch.setenv("DATABASE_URL", release_database)
    await reset_db_globals()
    try:
        yield release_database
    finally:
        await db.close_all()


@pytest.fixture
def production_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key, value in {
        "AGENT_ENV": "production",
        "SERVER_URL": "http://localhost:3000",
        "INTERNAL_SECRET": "session-test",
        "ANTHROPIC_API_KEY": "session-test",
        "INWORLD_API_KEY": "session-test",
    }.items():
        monkeypatch.setenv(key, value)


async def apply_release(dsn: str) -> tuple[int, str]:
    version = f"session-content-{uuid4().hex}"
    with pytest.MonkeyPatch.context() as env:
        production_mode(env)
        env.setenv("RELEASE_VERSION", version)
        await seed_content.main()
    newest = (await release_history(dsn))[-1]
    assert newest["version"] == version
    return newest["id"], version


async def saved_versions(player_id: str, session_id: str) -> tuple[int | None, int | None, str | None]:
    row = await (await db.get_pool()).fetchrow(
        """
        SELECT s.content_release_start_id, s.content_release_end_id, s.code_version
        FROM sessions s JOIN session_members m USING (session_id)
        WHERE m.player_id=$1 AND s.session_id=$2
        ORDER BY m.interval_id LIMIT 1
        """,
        player_id,
        session_id,
    )
    assert row is not None
    return row["content_release_start_id"], row["content_release_end_id"], row["code_version"]


async def test_reconnected_session_keeps_start_release_and_code(
    release_db: str, livekit_server: dict[str, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    start, release_a = await apply_release(release_db)
    monkeypatch.setenv("RELEASE_VERSION", CODE)
    prepare = partial(prepare_persisted_player, location=LOCATION, companion="fixture_rook")
    async with episode(livekit_server, tmp_path, prepare=prepare, initial_agent="ExplorationAgent") as run:
        await until(lambda: run.instructed(LOCATION))
        end, release_b = await apply_release(release_db)
        monkeypatch.setenv("RELEASE_VERSION", NEXT_CODE)
        await run.reconnect()
        await until(lambda: run.instructed("The player reconnected after a brief drop."))
        with patch("session_end.generate_session_summary", side_effect=RuntimeError("recap unavailable")) as summarize:
            await send(run.player)
            sd = run.session.userdata
            await wait_until(lambda: sd.session_end_task is not None)
            with pytest.raises(RuntimeError, match="recap unavailable"):
                await join_end(sd)
        assert await saved_versions(run.player_id, sd.session_id) == (start, end, CODE)
        assert (
            await (await db.get_pool()).fetchval("SELECT end_reason FROM sessions WHERE session_id=$1", sd.session_id)
            == "player_leave"
        )
        summarize.assert_awaited_once()
        for marker in (release_a, release_b, CODE, NEXT_CODE):
            assert not run.instructed(marker)
            assert marker not in repr(summarize.await_args)


async def test_creation_timeout_records_the_unchanged_release(
    release_db: str, livekit_server: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    release_id, _ = await apply_release(release_db)
    monkeypatch.setenv("RELEASE_VERSION", CODE)
    async with LimitsHarness(livekit_server, location=LOCATION) as harness:
        pid = await harness.player()
        await (await db.get_pool()).execute("UPDATE players SET data='{}'::jsonb WHERE player_id=$1", pid)
        job = await harness.start(pid)
        sd = await job.wait()
        assert job.started_agent == "PrologueAgent"
        await harness.advance(300)
        await until(lambda: harness.instructions("Still with me?"))
        await harness.advance(600)
        await harness.ended(job)
        assert await saved_versions(pid, sd.session_id) == (release_id, release_id, CODE)


async def test_guest_and_host_share_start_stamp_after_a_release(
    release_db: str, livekit_server: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    start, release_a = await apply_release(release_db)
    monkeypatch.setenv("RELEASE_VERSION", CODE)
    for key, value in (("URL", "ws_url"), ("API_KEY", "api_key"), ("API_SECRET", "api_secret")):
        monkeypatch.setenv(f"LIVEKIT_{key}", livekit_server[value])

    async with RecapHarness(livekit_server, location=LOCATION) as harness:
        host, guest = await harness.player(), await harness.player()
        job = await harness.start(host)
        sd = await job.wait()
        assert sd.multiplayer_owner is not None
        lifecycle = sd.multiplayer_owner.lifecycle
        room = await join(job, guest)
        try:
            await wait_until(lambda: lifecycle.current_generation(guest) is not None)
            assert await lifecycle.authorize(guest) is not None
            queue = asyncio.Queue()
            register_data_packet_collector(room, topic="game_events", queue=queue)
            end, release_b = await apply_release(release_db)
            monkeypatch.setenv("RELEASE_VERSION", NEXT_CODE)
            await send(room)
            packet = await end_packet(queue)
            assert packet["player_id"] == guest
            assert sd.departure_task is not None
            await sd.departure_task
            assert await saved_versions(guest, sd.session_id) == (start, None, CODE)
            end, release_c = await apply_release(release_db)

            await send(job.player)
            await wait_until(lambda: sd.session_end_task is not None)
            await join_end(sd)
            assert await saved_versions(guest, sd.session_id) == (start, end, CODE)
            assert await saved_versions(host, sd.session_id) == (start, end, CODE)
            body = json.dumps(packet)
            for marker in (release_a, release_b, release_c, CODE, NEXT_CODE):
                assert marker not in body
            assert {"content_release_id", "content_release_end_id", "code_version"}.isdisjoint(packet)
        finally:
            await aclose_room(room)


async def test_resave_preserves_session_and_historical_stamps(
    release_db: str, livekit_server: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    start, _ = await apply_release(release_db)
    monkeypatch.setenv("RELEASE_VERSION", CODE)
    async with RecapHarness(livekit_server, location=LOCATION) as harness:
        pid = await harness.player()
        job = await harness.start(pid)
        sd = await job.wait()
        await send(job.player)
        await wait_until(lambda: sd.session_end_task is not None)
        await join_end(sd)
        pool = await db.get_pool()
        await pool.execute(
            """
            INSERT INTO session_summaries (player_id, session_id, data, content_release_id, content_release_end_id, code_version)
            VALUES ($1, 'historical', '{}', $2, $2, $3)
            """,
            pid,
            start,
            CODE,
        )
        await apply_release(release_db)
        async with db.transaction() as conn:
            for sid in (sd.session_id, "historical"):
                await db_mutations.save_session_summary(pid, sid, {"summary": "last"}, conn=conn)
        assert await saved_versions(pid, sd.session_id) == (start, start, CODE)
        rows = await pool.fetch(
            """
            SELECT session_id, data, content_release_id, content_release_end_id, code_version
            FROM session_summaries WHERE player_id=$1
            """,
            pid,
        )
        assert {row["session_id"]: tuple(row)[1:] for row in rows} == {
            sd.session_id: ('{"summary": "last"}', None, None, None),
            "historical": ('{"summary": "last"}', start, start, CODE),
        }


@pytest.mark.parametrize("command", ["agent", "worker"])
async def test_production_preflight_refuses_empty_release_history(
    reset_db_pool: str, production_env: None, caplog: pytest.LogCaptureFixture, command: str
) -> None:
    with caplog.at_level(logging.INFO, logger="divineruin.preflight"), pytest.raises(SystemExit) as refusal:
        await production_preflight(command)
    assert refusal.value.code == 1
    assert "Production preflight requires a recorded release in content_releases" in caplog.text
    assert "preflight complete" not in caplog.text


async def test_production_preflight_accepts_recorded_history(
    release_db: str, production_env: None, caplog: pytest.LogCaptureFixture
) -> None:
    await apply_release(release_db)
    with caplog.at_level(logging.INFO, logger="divineruin.preflight"):
        await production_preflight("agent")
    assert "preflight complete" in caplog.text


async def test_development_session_saves_without_release_history(
    reset_db_pool: str, livekit_server: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AGENT_ENV", "development")
    monkeypatch.delenv("RELEASE_VERSION", raising=False)
    async with RecapHarness(livekit_server, location=LOCATION) as harness:
        pid = await harness.player()
        job = await harness.start(pid)
        sd = await job.wait()
        await send(job.player)
        await wait_until(lambda: sd.session_end_task is not None)
        await join_end(sd)
        assert await saved_versions(pid, sd.session_id) == (None, None, "dev")
