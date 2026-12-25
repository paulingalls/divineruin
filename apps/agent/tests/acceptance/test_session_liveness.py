# proof-family: sessions
"""The worker closes expired room jobs at their final heartbeat."""

import asyncio
from datetime import timedelta
from unittest.mock import patch

import pytest
from acceptance.fresh_recap_harness import RecapHarness
from acceptance.release_session_peer import release_session
from acceptance.test_leave_summary import join_end, send, wait_until
from acceptance.test_session_versions import apply_release
from acceptance.test_session_versions import release_database as release_database
from acceptance.test_session_versions import release_db as release_db

import async_worker
import db
import session_ledger


async def lifetime(sid):
    return await (await db.get_pool()).fetchrow("SELECT * FROM sessions WHERE session_id = $1", sid)


async def wait_for_renewal(sid, initial):
    async with asyncio.timeout(10):
        while (row := await lifetime(sid))["last_alive_at"] <= initial:
            await asyncio.sleep(0.02)
    return row


async def test_killed_job_closes_at_last_heartbeat(release_db, livekit_server, tmp_path, monkeypatch):
    start, _ = await apply_release(release_db)
    monkeypatch.setattr(session_ledger, "STALE_AFTER", timedelta(milliseconds=900))
    async with (
        release_session(livekit_server, tmp_path, "survivor", location="fixture_quay", heartbeat=0.1) as (_, control),
        release_session(livekit_server, tmp_path, "victim", location="fixture_quay", heartbeat=0.1, preserve=True) as (
            victim,
            dead,
        ),
    ):
        sid, pid = dead["session_id"], dead["player_id"]
        try:
            initial = await lifetime(sid)
            renewed = await wait_for_renewal(sid, initial["started_at"])
            await victim.kill()
            before = await lifetime(sid)
            assert before["last_alive_at"] >= renewed["last_alive_at"]
            assert before["ended_at"] is None
            await async_worker.poll_once()
            assert await lifetime(sid) == before
            newer, _ = await apply_release(release_db)
            assert newer > start
            await asyncio.sleep(0.95)
            await async_worker.poll_once()
            closed = await lifetime(sid)
            assert closed["end_reason"] == "lost"
            assert closed["ended_at"] == closed["last_alive_at"] == before["last_alive_at"]
            assert closed["content_release_start_id"] == closed["content_release_end_id"] == start
            pool = await db.get_pool()
            assert (
                await pool.fetchval("SELECT left_at FROM session_members WHERE session_id = $1", sid)
                == closed["ended_at"]
            )
            assert (await lifetime(control["session_id"]))["ended_at"] is None
            assert await pool.fetchval("SELECT 1 FROM session_summaries WHERE session_id = $1", sid) is None
            await apply_release(release_db)
            await async_worker.poll_once()
            assert await lifetime(sid) == closed
        finally:
            await (await db.get_pool()).execute("DELETE FROM players WHERE player_id = $1", pid)
            await (await db.get_redis()).delete(f"session_outcome:{pid}")


@pytest.mark.parametrize("winner", ["renewal", "leave", "lost"])
async def test_stale_candidate_rechecks_locked_row(livekit_server, reset_db_pool, monkeypatch, winner):
    monkeypatch.setattr(session_ledger, "STALE_AFTER", timedelta(milliseconds=25))
    async with RecapHarness(livekit_server, location="fixture_quay") as harness:
        pid = await harness.player()
        job = await harness.start(pid)
        sd = await job.wait()
        sid = sd.session_id
        before = await lifetime(sid)
        await asyncio.sleep(0.05)
        selected, proceed = asyncio.Event(), asyncio.Event()
        close = session_ledger.close

        async def held(pool, session_id, reason, **kwargs):
            if reason == "lost" and session_id == sid:
                selected.set()
                await proceed.wait()
            return await close(pool, session_id, reason, **kwargs)

        with patch("session_ledger.close", side_effect=held):
            poll = asyncio.create_task(async_worker.poll_once())
            try:
                async with asyncio.timeout(10):
                    await selected.wait()
                if winner == "renewal":
                    assert await session_ledger.renew(await db.get_pool(), sid)
                elif winner == "leave":
                    await send(job.player)
                    await wait_until(lambda: sd.session_end_task is not None)
                    await join_end(sd)
                won = await lifetime(sid)
            finally:
                proceed.set()
                await poll
        after = await lifetime(sid)
        if winner == "lost":
            assert after["end_reason"] == "lost"
            assert after["ended_at"] == before["last_alive_at"]
            control = await harness.start(await harness.player())
            control_sd = await control.wait()
            await send(job.player)
            await wait_until(lambda: sd.session_end_task is not None)
            await join_end(sd)
            assert await lifetime(sid) == after
            assert (await lifetime(control_sd.session_id))["ended_at"] is None
        else:
            assert after == won
            assert after["end_reason"] == ("player_leave" if winner == "leave" else None)


async def test_heartbeat_recovers_after_database_write_error(livekit_server, reset_db_pool, monkeypatch, caplog):
    monkeypatch.setattr("session_lifetime.HEARTBEAT_SECONDS", 0.05)
    renew = session_ledger.renew
    failed = asyncio.Event()

    async def fail_once(pool, sid):
        if not failed.is_set():
            failed.set()
            raise RuntimeError("heartbeat database failure")
        return await renew(pool, sid)

    with patch("session_ledger.renew", side_effect=fail_once):
        async with RecapHarness(livekit_server, location="fixture_quay") as harness:
            pid = await harness.player()
            job = await harness.start(pid)
            sd = await job.wait()
            async with asyncio.timeout(10):
                await failed.wait()
            row = await lifetime(sd.session_id)
            renewed = await wait_for_renewal(sd.session_id, row["last_alive_at"])
            assert renewed["ended_at"] is None
            assert f"Failed to renew session {sd.session_id}" in caplog.text
