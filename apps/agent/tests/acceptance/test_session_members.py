# proof-family: sessions
"""Party admission and removal write the intervals for the registered room."""

import asyncio
from unittest.mock import patch

import pytest
from acceptance._livekit_client import aclose_room, register_data_packet_collector
from acceptance.fresh_recap_harness import RecapHarness
from acceptance.manual_sleep import ManualSleep
from acceptance.test_leave_summary import end_packet, join, join_end, send, wait_until

import db
from participant_lifecycle import RECONNECT_GRACE_S


async def intervals(session_id):
    return await (await db.get_pool()).fetch(
        """
        SELECT player_id, joined_at, left_at FROM session_members
        WHERE session_id = $1 ORDER BY interval_id
        """,
        session_id,
    )


async def admit(job, sd, player):
    room = await join(job, player)
    lifecycle = sd.multiplayer_owner.lifecycle
    await wait_until(lambda: lifecycle.current_generation(player) is not None)
    assert await lifecycle.authorize(player) is not None
    return room


@pytest.mark.parametrize("leaving_host", [False, True], ids=["guest-rejoins", "host-handoff"])
async def test_member_interval_follows_committed_departure(livekit_server, reset_db_pool, monkeypatch, leaving_host):
    for key, value in (("URL", "ws_url"), ("API_KEY", "api_key"), ("API_SECRET", "api_secret")):
        monkeypatch.setenv(f"LIVEKIT_{key}", livekit_server[value])
    async with RecapHarness(livekit_server, location="fixture_quay") as harness:
        host, guest = await harness.player(), await harness.player()
        job = await harness.start(host)
        sd = await job.wait()
        pool = await db.get_pool()
        before_join = await pool.fetchval("SELECT clock_timestamp()")
        room = await admit(job, sd, guest)
        entered, release = asyncio.Event(), asyncio.Event()
        try:
            sid = sd.session_id
            initial = await intervals(sid)
            assert [row["player_id"] for row in initial] == [host, guest]
            latest_join = await pool.fetchval("SELECT clock_timestamp()")
            assert initial[0]["joined_at"] < before_join <= initial[1]["joined_at"] <= latest_join
            assert all(row["left_at"] is None for row in initial)
            departing = job.player if leaving_host else room
            queue = asyncio.Queue()
            register_data_packet_collector(departing, topic="game_events", queue=queue)

            async def refuse(*_args):
                entered.set()
                await release.wait()
                raise RuntimeError("held removal failed")

            with patch("room_admin.remove_player", side_effect=refuse):
                await send(departing)
                async with asyncio.timeout(15):
                    await entered.wait()
                    assert not (await end_packet(queue)).get("cancelled")
                    assert await intervals(sid) == initial
                    release.set()
                    with pytest.raises(RuntimeError, match="held removal failed"):
                        assert sd.departure_task is not None
                        await sd.departure_task
                    assert (await end_packet(queue))["cancelled"]
            assert await intervals(sid) == initial
            leaver, survivor = (host, guest) if leaving_host else (guest, host)
            before_leave = await pool.fetchval("SELECT clock_timestamp()")
            try:
                if leaving_host:
                    owner = sd.reconnection_owner
                    assert owner is not None
                    clock = ManualSleep()
                    owner.sleep = clock
                    await aclose_room(job.player)
                    await wait_until(lambda: owner.is_disconnected(host) and bool(clock.waiters))
                    assert await intervals(sid) == initial
                    await clock.advance(RECONNECT_GRACE_S)
                    await wait_until(lambda: sd.primary_player_id == guest and sd.departing_player_id is None)
                else:
                    await send(departing)
                    assert not (await end_packet(queue)).get("cancelled")
                    assert sd.departure_task is not None
                    await sd.departure_task
            finally:
                latest_leave = await pool.fetchval("SELECT clock_timestamp()")
                left = {row["player_id"]: row["left_at"] for row in await intervals(sid)}
                assert left[leaver] is not None and before_leave <= left[leaver] <= latest_leave
                assert left[survivor] is None
            assert sd.primary_player_id == survivor
            assert await pool.fetchval("SELECT ended_at FROM sessions WHERE session_id = $1", sid) is None

            if not leaving_host:
                await aclose_room(room)
                other = await harness.start(guest)
                other_sd = await other.wait()
                other_interval = await intervals(other_sd.session_id)
                room = await admit(job, sd, guest)
                queue = asyncio.Queue()
                register_data_packet_collector(room, topic="game_events", queue=queue)
                await send(room)
                assert not (await end_packet(queue)).get("cancelled")
                assert sd.departure_task is not None
                try:
                    await sd.departure_task
                finally:
                    rejoined = await intervals(sid)
                    assert rejoined[1]["left_at"] == left[guest]
                    assert rejoined[2]["left_at"] is not None
                    assert await intervals(other_sd.session_id) == other_interval
                await job.delete_room()
            else:
                await send(room)
            await wait_until(lambda: sd.session_end_task is not None)
            await join_end(sd)
            terminal = await pool.fetchrow(
                "SELECT host_player_id, ended_at, end_reason FROM sessions WHERE session_id = $1", sid
            )
            assert terminal["host_player_id"] == host
            assert terminal["end_reason"] == ("player_leave" if leaving_host else "job_shutdown")
            end = terminal["ended_at"]
            final = await intervals(sid)
            assert len(final) == (2 if leaving_host else 3)
            assert final[0]["left_at"] == (left[host] if leaving_host else end)
            assert final[1]["left_at"] == (end if leaving_host else left[guest])
            if not leaving_host:
                assert final[2]["player_id"] == guest
                assert left[guest] < final[2]["joined_at"] <= final[2]["left_at"] < end
        finally:
            release.set()
            await aclose_room(room)


async def test_player_deletion_cascades_only_owned_intervals(livekit_server, reset_db_pool, monkeypatch):
    monkeypatch.setattr("session_lifetime.HEARTBEAT_SECONDS", 600)
    async with RecapHarness(livekit_server, location="fixture_quay") as harness:
        host, guest, bystander = [await harness.player() for _ in range(3)]
        job = await harness.start(host)
        sd = await job.wait()
        other = await harness.start(bystander)
        other_sd = await other.wait()
        pool = await db.get_pool()
        other_alive = await pool.fetchval(
            "SELECT last_alive_at FROM sessions WHERE session_id = $1", other_sd.session_id
        )
        room = await admit(job, sd, guest)
        survivor = await admit(job, sd, bystander)
        try:
            assert (
                await pool.fetchval("SELECT last_alive_at FROM sessions WHERE session_id = $1", other_sd.session_id)
                == other_alive
            )
            await job.delete_room()
            await job.task
            await other.delete_room()
            await other.task
            assert [row["player_id"] for row in await intervals(sd.session_id)] == [host, guest, bystander]
            unrelated = await intervals(other_sd.session_id)
            pool = await db.get_pool()
            other_end = await pool.fetchval("SELECT ended_at FROM sessions WHERE session_id = $1", other_sd.session_id)
            assert unrelated[0]["left_at"] == other_end
            await pool.execute("DELETE FROM players WHERE player_id = $1", guest)
            assert [row["player_id"] for row in await intervals(sd.session_id)] == [host, bystander]
            await pool.execute("DELETE FROM players WHERE player_id = $1", host)
            assert await pool.fetchval("SELECT 1 FROM sessions WHERE session_id = $1", sd.session_id) is None
            assert await intervals(sd.session_id) == []
            assert await intervals(other_sd.session_id) == unrelated
            assert await pool.fetchval("SELECT 1 FROM players WHERE player_id = $1", bystander) == 1
        finally:
            await aclose_room(room)
            await aclose_room(survivor)


async def test_rejected_place_admission_leaves_no_interval(livekit_server, reset_db_pool):
    async with RecapHarness(livekit_server, location="fixture_quay") as harness:
        host, guest = await harness.player(), await harness.player()
        job = await harness.start(host)
        sd = await job.wait()
        assert sd.multiplayer_owner is not None
        lifecycle = sd.multiplayer_owner.lifecycle
        with patch("session_hydration.admit_player_places", side_effect=RuntimeError("place admission refused")):
            room = await join(job, guest)
            try:
                await wait_until(lambda: lifecycle.current_generation(guest) is not None)
                with pytest.raises(RuntimeError, match="party hydration failed") as refused:
                    await lifecycle.authorize(guest)
                assert str(refused.value.__cause__) == "place admission refused"
                assert not sd.party.contains(guest)
                assert [row["player_id"] for row in await intervals(sd.session_id)] == [host]
            finally:
                await aclose_room(room)
