# proof-family: sessions
"""Durable session registration and closure through a local LiveKit job."""

import asyncio
import json
from functools import partial
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import asyncpg
import pytest
from acceptance._livekit_client import aclose_room
from acceptance.first_episode_harness import episode, prepare_persisted_player
from acceptance.fresh_recap_harness import RecapHarness
from acceptance.manual_sleep import ManualSleep
from acceptance.play_event_rows import ledger_rows
from acceptance.test_fresh_recap import outcome
from acceptance.test_leave_summary import join, join_end, server_request, wait_until

import db
import db_queries
import session_ledger
import session_outcome
import session_room_ownership
from participant_lifecycle import RECONNECT_GRACE_S
from session_lifetime import SessionLifetime


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["returning", "creation", "guided"])
async def test_session_registered_before_player_hydration(livekit_server, reset_db_pool, monkeypatch, mode):
    monkeypatch.setenv("RELEASE_VERSION", "session-row-build")
    async with RecapHarness(livekit_server, location="fixture_quay") as harness:
        pid = await harness.player(create=mode != "creation", beat=1 if mode == "guided" else "complete")
        pool = await db.get_pool()
        before = await pool.fetchrow("SELECT data FROM players WHERE player_id = $1", pid)
        expected_release = await db.latest_content_release()
        observed = []
        get_player = db_queries.get_player

        async def observe(player_id, *args, **kwargs):
            if player_id == pid and not observed:
                async with (await db.get_pool()).acquire() as conn:
                    observed.append(
                        await conn.fetchrow(
                            """
                            SELECT s.*, m.joined_at, m.left_at, p.data,
                                   (SELECT data->>'title' FROM prompt_world WHERE id = 'prompt_world') AS title
                            FROM sessions s JOIN session_members m USING (session_id)
                            JOIN players p ON p.player_id = m.player_id
                            WHERE s.host_player_id = $1 AND m.player_id = $1
                            """,
                            pid,
                        )
                    )
            return await get_player(player_id, *args, **kwargs)

        with patch("db_queries.get_player", side_effect=observe):
            job = await harness.start(pid)
            sd = await job.wait()
        (row,) = observed
        assert row is not None
        assert row["session_id"] == sd.session_id
        assert row["data"] == (before["data"] if before else "{}")
        assert row["started_at"] == row["joined_at"] == row["last_alive_at"]
        assert row["left_at"] is row["ended_at"] is row["end_reason"] is None
        assert row["pack"] == row["title"]
        assert row["content_release_start_id"] == expected_release
        assert row["code_version"] == "session-row-build"
        assert (
            job.started_agent
            == {"returning": "ExplorationAgent", "creation": "PrologueAgent", "guided": "GuidedSceneAgent"}[mode]
        )


async def verify_account(email):
    root = Path(__file__).resolve().parents[4]
    auth_module = root / "apps/server/src/auth.ts"
    script = f"""
        process.env.JWT_SECRET = "ab".repeat(32);
        const {{ handleVerifyCode }} = await import({json.dumps(str(auth_module))});
        const response = await handleVerifyCode(new Request("http://localhost/api/auth/verify-code", {{
            method: "POST",
            headers: {{ "Content-Type": "application/json" }},
            body: JSON.stringify({{ email: {json.dumps(email)}, code: "123456" }}),
        }}));
        const body = await response.json();
        console.log(JSON.stringify({{ status: response.status, id: body.player_id }}));
        const {{ sql }} = await import({json.dumps(str(root / "apps/server/src/db.ts"))});
        await sql.close();
    """
    child = await asyncio.create_subprocess_exec(
        "bun",
        "--no-env-file",
        "--eval",
        script,
        cwd=root,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, stderr = await asyncio.wait_for(child.communicate(), 20)
    finally:
        if child.returncode is None:
            child.kill()
            await child.wait()
    assert child.returncode == 0, stderr.decode()
    result = json.loads(stdout)
    assert result["status"] == 200
    return result["id"]


async def test_auth_player_account_survives_registration(livekit_server, reset_db_pool):
    async with RecapHarness(livekit_server, location="fixture_quay") as harness:
        pool = await db.get_pool()
        email = f"session-{uuid4().hex}@example.test"
        await pool.execute("INSERT INTO signin_allowlist (email) VALUES ($1)", email)
        account = await pool.fetchval("INSERT INTO accounts (email) VALUES ($1) RETURNING id", email)
        await pool.execute(
            "INSERT INTO auth_codes (account_id, code, expires_at) VALUES ($1, '123456', now() + interval '1 hour')",
            account,
        )
        pid = await verify_account(email)
        harness.players.append(pid)
        before = await pool.fetchrow("SELECT account_id, data, updated_at FROM players WHERE player_id = $1", pid)
        assert before["account_id"] == account and json.loads(before["data"]) == {}
        job = await harness.start(pid)
        sd = await job.wait()
        assert job.started_agent == "PrologueAgent"
        pool = await db.get_pool()
        assert (
            await pool.fetchrow("SELECT account_id, data, updated_at FROM players WHERE player_id = $1", pid) == before
        )
        assert await pool.fetchval("SELECT host_player_id FROM sessions WHERE session_id = $1", sd.session_id) == pid


@pytest.mark.parametrize("replaced", [False, True], ids=["failed-slot", "preserve-winner"])
async def test_registration_rollback_compensates_only_its_own_outcome(livekit_server, reset_db_pool, replaced):
    async with RecapHarness(livekit_server, location="fixture_quay") as harness:
        pid = await harness.player(create=False)
        pool = await db.get_pool()
        await pool.execute(
            """
            CREATE OR REPLACE FUNCTION reject_session_interval() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
                RAISE EXCEPTION 'test session interval rejected' USING ERRCODE = 'P0017';
            END $$;
            CREATE TRIGGER test_reject_session_interval BEFORE INSERT ON session_members
            FOR EACH ROW EXECUTE FUNCTION reject_session_interval();
            """
        )
        redis = await db.get_redis()
        key = f"session_outcome:{pid}"
        original = session_ledger.register
        winning: list[tuple[str, str | bytes | None, int, SessionLifetime]] = []
        rejected_id = None

        async def register(pool_for_row, sid, player_id, versions):
            nonlocal rejected_id
            try:
                return await original(pool_for_row, sid, player_id, versions)
            except asyncpg.PostgresError:
                rejected_id = sid
                assert await pool.fetchval("SELECT 1 FROM players WHERE player_id = $1", pid) is None
                if replaced:
                    await pool.execute("DROP TRIGGER test_reject_session_interval ON session_members")
                    with patch("session_outcome.WAIT_S", 0.01):
                        async with session_outcome.startup(pid, "winning-room", versions) as (
                            new_sid,
                            predecessor,
                            lifetime,
                        ):
                            assert new_sid is not None and predecessor is not None and lifetime is not None
                            winning.append((new_sid, await redis.get(key), await redis.pexpiretime(key), lifetime))
                raise

        try:
            with patch("session_ledger.register", side_effect=register):
                job = await harness.start(pid)
                with pytest.raises(asyncpg.PostgresError, match="test session interval rejected") as rejected:
                    await job.wait()
            assert getattr(rejected.value, "sqlstate", None) == "P0017"
            assert job.started_agent == "" and not job.greetings
            assert rejected_id is not None
            assert await pool.fetchval("SELECT 1 FROM sessions WHERE session_id = $1", rejected_id) is None
            if replaced:
                (winner,) = winning
                assert (await redis.get(key), await redis.pexpiretime(key)) == winner[1:3]
                assert await pool.fetchval("SELECT 1 FROM sessions WHERE session_id = $1", winner[0]) == 1
            else:
                assert await outcome(pid) == {"session_id": rejected_id, "state": "failed"}
        finally:
            for winner in winning:
                await winner[3].close("job_shutdown")
            await pool.execute("DROP FUNCTION IF EXISTS reject_session_interval() CASCADE")


async def test_reconnect_keeps_interval_until_grace_expires(livekit_server, reset_db_pool):
    async with RecapHarness(livekit_server, location="fixture_quay") as harness:
        pid = await harness.player()
        job = await harness.start(pid)
        sd = await job.wait()
        owner = sd.reconnection_owner
        assert owner is not None
        manual = ManualSleep()
        owner.sleep = manual
        pool = await db.get_pool()

        async def presence():
            return await pool.fetch(
                "SELECT joined_at, left_at FROM session_members WHERE session_id = $1", sd.session_id
            )

        initial = await presence()
        assert len(initial) == 1 and initial[0]["left_at"] is None
        await aclose_room(job.player)
        await wait_until(lambda: owner.is_disconnected(pid) and len(manual.waiters) == 1)
        job.player = await join(job, pid)
        await wait_until(lambda: not owner.is_disconnected(pid))
        await manual.advance(RECONNECT_GRACE_S)
        assert await presence() == initial
        assert sd.session_end_task is None

        await aclose_room(job.player)
        await wait_until(lambda: owner.is_disconnected(pid) and len(manual.waiters) == 2)
        await manual.advance(RECONNECT_GRACE_S)
        await wait_until(lambda: sd.session_end_task is not None)
        await join_end(sd)
        ended = await pool.fetchrow("SELECT ended_at, end_reason FROM sessions WHERE session_id = $1", sd.session_id)
        assert ended["end_reason"] == "disconnect"
        final = await presence()
        assert [tuple(row) for row in final] == [(initial[0]["joined_at"], ended["ended_at"])]


@pytest.mark.parametrize("order", ["close-before-remap", "remap-before-close"])
async def test_replacement_closes_registered_session_as_takeover(livekit_server, reset_db_pool, order):
    root = Path(__file__).resolve().parents[4]
    fixture = root / "apps/server/src/session-room-process.fixture.ts"
    async with RecapHarness(livekit_server, location="fixture_quay") as harness:
        pid = await harness.player(create=False)
        previous = await harness.start(pid)
        sd = await previous.wait()
        assert (await server_request(pid, "token", previous.room_name))["status"] == 200
        replacement_room = f"replacement-{pid}"
        script = f"""
            const emit = console.log;
            console.log = console.error;
            const {{installSeam, request}} = await import({json.dumps(str(fixture))});
            await installSeam(async call => {{
                if (call.operation === "delete") {{
                    emit("DELETE:" + call.room);
                    await Bun.stdin.text();
                }}
            }});
            const result = await request({json.dumps(pid)}, "token", {{room_name: {json.dumps(replacement_room)}}});
            emit("RESULT:" + JSON.stringify(result.status));
            Bun.redis.close();
        """
        child = await asyncio.create_subprocess_exec(
            "bun",
            "--env-file=.env",
            "--eval",
            script,
            cwd=root,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        assert child.stdin is not None and child.stdout is not None and child.stderr is not None
        takeover_check = asyncio.Event()
        real_check = session_room_ownership.replaced_room

        async def observed(*args):
            takeover_check.set()
            return await real_check(*args)

        try:
            with patch("session_room_ownership.replaced_room", side_effect=observed):
                async with asyncio.timeout(20):
                    assert (await child.stdout.readline()).decode().strip() == f"DELETE:{previous.room_name}"
                    if order == "close-before-remap":
                        await previous.delete_room()
                        await takeover_check.wait()
                        assert await outcome(pid) == {"session_id": sd.session_id, "state": "failed"}
                    child.stdin.close()
                    assert (await child.stdout.readline()).decode().strip() == "RESULT:200"
                    assert await child.wait() == 0, (await child.stderr.read()).decode()
                    if order == "remap-before-close":
                        await previous.delete_room()
                    replacement = await harness.start(pid, room_name=replacement_room)
                    new = await replacement.wait()
                    await previous.task
            pool = await db.get_pool()
            rows = await pool.fetch(
                "SELECT session_id, ended_at, end_reason FROM sessions WHERE host_player_id = $1 ORDER BY started_at",
                pid,
            )
            assert [row["session_id"] for row in rows] == [sd.session_id, new.session_id]
            assert rows[0]["end_reason"] == "takeover" and rows[0]["ended_at"] is not None
            assert rows[1]["end_reason"] is rows[1]["ended_at"] is None
            redis = await db.get_redis()
            assert await redis.get(f"player_room:{pid}") == replacement_room
            assert await outcome(pid) == {"session_id": new.session_id, "state": "live"}
            await redis.delete(
                f"player_room:{pid}", f"room_owner:{replacement_room}", f"room_dispatched:{replacement_room}"
            )
        finally:
            if child.returncode is None:
                child.kill()
                await child.wait()


async def test_takeover_during_the_greeting_keeps_its_recap_and_reason(livekit_server, reset_db_pool):
    async with RecapHarness(livekit_server, location="fixture_quay") as harness:
        pid = await harness.player()
        speaking = asyncio.Event()

        async def greeting(*_args, **_kwargs):
            speaking.set()
            await asyncio.Event().wait()

        with patch("agent.deliver_speech", side_effect=greeting):
            job = await harness.start(pid)
            async with asyncio.timeout(20):
                await speaking.wait()
            sid = job.episode.session.userdata.session_id
            redis = await db.get_redis()
            await redis.set(f"player_room:{pid}", "replacement-room", ex=120)
            await job.delete_room()
            # LiveKit gives the entrypoint 15 seconds before it cancels the greeting.
            async with asyncio.timeout(50):
                await asyncio.shield(job.task)
        pool = await db.get_pool()
        assert await pool.fetchval("SELECT end_reason FROM sessions WHERE session_id = $1", sid) == "takeover"
        assert await pool.fetchval("SELECT 1 FROM session_summaries WHERE session_id = $1", sid) == 1
        assert await outcome(pid) == {"session_id": sid, "state": "saved"}
        await (await db.get_redis()).delete(f"player_room:{pid}")


async def test_interrupted_commit_ack_closes_registered_row(livekit_server, reset_db_pool):
    async with RecapHarness(livekit_server, location="fixture_quay") as harness:
        pid = await harness.player(create=False)
        register = session_ledger.register

        async def interrupted(*args):
            await register(*args)
            raise asyncio.CancelledError("registration acknowledgement interrupted")

        with patch("session_ledger.register", side_effect=interrupted):
            job = await harness.start(pid)
            with pytest.raises(asyncio.CancelledError, match="acknowledgement interrupted"):
                await job.wait()
        assert not job.started_agent
        pool = await db.get_pool()
        row = await pool.fetchrow(
            """
            SELECT s.end_reason, s.ended_at, m.left_at FROM sessions s JOIN session_members m USING (session_id)
            WHERE s.host_player_id = $1
            """,
            pid,
        )
        assert row["end_reason"] == "startup_failed"
        assert row["ended_at"] is not None and row["ended_at"] == row["left_at"]


@pytest.mark.parametrize("trigger", ["spoken-leave", "unattributed-close", "limits-error"])
async def test_solo_close_keeps_the_declared_cause(livekit_server, reset_db_pool, tmp_path, trigger):
    prepare = partial(prepare_persisted_player, location="fixture_quay", companion="fixture_rook")
    async with episode(livekit_server, tmp_path, prepare=prepare, initial_agent="ExplorationAgent") as run:
        sd = run.session.userdata
        if trigger == "spoken-leave":
            receipt = await run.turn("end_session", reason="I need to go")
            assert not receipt.is_error, receipt.output
        elif trigger == "limits-error":
            limits = sd.limits
            assert limits is not None
            with patch.object(limits.clock, "wait", side_effect=RuntimeError("limits clock failed")):
                limits.wake.set()
                await wait_until(lambda: sd.session_end_task is not None)
        else:
            await run.session.aclose()
        await wait_until(lambda: sd.session_end_task is not None)
        await join_end(sd)
        row = await (await db.get_pool()).fetchrow(
            "SELECT end_reason, ended_at FROM sessions WHERE session_id=$1", sd.session_id
        )
        assert row["end_reason"] == ("player_leave" if trigger == "spoken-leave" else "error")
        assert row["ended_at"] is not None
        if trigger == "spoken-leave":
            [(link, event)] = await ledger_rows(await db.get_pool(), sd.primary_player_id, "tool")
            assert link == sd.session_id
            assert event == {"name": "end_session", "outcome": "ok", "duration_ms": event["duration_ms"]}
