# proof-family: sessions
"""Re-entry follows the producer's committed outcome over real PG/Valkey/LiveKit."""

import asyncio
import json
import logging
import time
from unittest.mock import patch

import pytest
from acceptance._livekit_client import aclose_room
from acceptance.fresh_recap_harness import RecapHarness
from acceptance.test_leave_summary import join, send, wait_until

import agent
import db
import db_mutations
import db_quest_queries
import session_outcome
from session_end import run_guest_departure

STALE = "Stale gulls cried."
FRESH = "Fresh bells rang."


async def outcome(pid):
    redis = await db.get_redis()
    raw = await redis.get(f"session_outcome:{pid}")
    return json.loads(raw) if raw else None


async def seed(pid, state, sid="older", *, row=True):
    if row:
        await db_mutations.save_session_summary(pid, sid, {"summary": STALE})
    redis = await db.get_redis()
    if state:
        await redis.set(f"session_outcome:{pid}", json.dumps({"session_id": sid, "state": state}), ex=7200)


async def overlapping(server, caplog, failure):
    async with RecapHarness(server, location="fixture_quay") as harness:
        pid = await harness.player()
        await seed(pid, None)
        first = await harness.start(pid)
        sd = await first.wait()
        assert await outcome(pid) == {"session_id": sd.session_id, "state": "live"}
        redis = await db.get_redis()
        assert 7100 < await redis.ttl(f"session_outcome:{pid}") <= 7200
        entered, release = asyncio.Event(), asyncio.Event()
        generate = __import__("session_end").generate_session_summary
        save = db_mutations.save_session_summary
        saved, built, terminal = [], [], []
        complete = session_outcome.complete
        build = agent._build_recap_instruction

        async def generation(state, *args, **kwargs):
            if state is sd:
                entered.set()
                await release.wait()
                if failure == "generation":
                    raise RuntimeError("injected generation failure")
            return await generate(state, *args, **kwargs)

        async def saving(player, sid, payload, **kwargs):
            if sid == sd.session_id and failure == "save":
                raise RuntimeError("injected save failure")
            await save(player, sid, payload, **kwargs)
            saved.append(sid)

        async def completion(player, sid, state, **kwargs):
            await complete(player, sid, state, **kwargs)
            terminal.append((sid, await outcome(player), await redis.ttl(f"session_outcome:{player}")))

        def recap(row):
            built.append((row, list(saved)))
            return build(row)

        caplog.clear()
        try:
            with (
                patch("session_end.generate_session_summary", side_effect=generation),
                patch("db_mutations.save_session_summary", side_effect=saving),
                patch("session_outcome.complete", side_effect=completion),
                patch("agent._build_recap_instruction", side_effect=recap),
            ):
                await first.delete_room()
                async with asyncio.timeout(10):
                    await entered.wait()
                second = await harness.start(pid)
                await asyncio.sleep(0.2)
                assert not second.greetings and not built
                prior = await db_quest_queries.get_last_session_summary(pid)
                assert prior is not None and prior["session_id"] == "older"
                started = time.monotonic()
                if failure != "timeout":
                    release.set()
                second_sd = await second.wait()
                assert second_sd.location_id == "fixture_quay"
                greeting = second.greetings[0]
                assert STALE not in greeting
                if failure:
                    assert FRESH not in greeting and "Last session:" not in greeting
                    assert built[0][0] is None
                    warnings = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
                    assert any(
                        pid in w and sd.session_id in w and ("timed out" if failure == "timeout" else "failed") in w
                        for w in warnings
                    )
                    if failure != "timeout":
                        assert time.monotonic() - started < 10
                    else:
                        assert time.monotonic() - started >= 14
                else:
                    assert all(
                        text in greeting for text in (FRESH, "Found a sword", "Spared the chief", "Deeper ruins await")
                    )
                    assert built[0][0]["session_id"] == sd.session_id
                    assert sd.session_id in built[0][1]
                if failure != "timeout":
                    expected = "failed" if failure else "saved"
                    assert any(
                        sid == sd.session_id and record == {"session_id": sid, "state": expected} and 7000 < ttl <= 7200
                        for sid, record, ttl in terminal
                    )
                assert await outcome(pid) == {"session_id": second_sd.session_id, "state": "live"}
                release.set()
                async with asyncio.timeout(35):
                    await asyncio.shield(first.task)
                assert await outcome(pid) == {"session_id": second_sd.session_id, "state": "live"}
                assert (
                    await (await db.get_pool()).fetchval(
                        "SELECT end_reason FROM sessions WHERE session_id = $1", sd.session_id
                    )
                    == "job_shutdown"
                )
        finally:
            release.set()


async def test_resuming_in_hollow_location_doubles_armor_wear(livekit_server, reset_db_pool):
    import event_types as E
    from combat_damage import _apply_damage
    from combat_damage_results import AutomaticDamageResult
    from combat_events import EventSink
    from db_mutations_inventory import set_equipped_flags, update_item_durability
    from session_data import CombatParticipant

    async with RecapHarness(livekit_server, location="fixture_quay") as harness:
        pid = await harness.player(location="fixture_cave")
        armor = "plate_armor"
        async with db.transaction() as conn:
            await db_mutations.add_inventory_item(pid, armor, 1, tainted=False, conn=conn)
            equipped = (armor, None)
            await set_equipped_flags(pid, equipped, [equipped], conn=conn)
            await update_item_durability(pid, armor, 10, conn=conn)
        job = await harness.start(pid)
        resumed = await job.wait()

        target = CombatParticipant(id=pid, name="Vale", type="player", hp_current=20, hp_max=20, initiative=10, ac=15)
        enemy = CombatParticipant(
            id="enemy", name="Mauler", type="enemy", hp_current=20, hp_max=20, initiative=5, ac=12
        )
        sink = EventSink()
        await _apply_damage(
            resumed,
            enemy,
            {"name": "Claw"},
            target,
            AutomaticDamageResult(4, "slashing"),
            target.ac,
            publish_roll=False,
            sink=sink,
        )
        (wear,) = [event.payload for event in sink.captured if event.event_type == E.ITEM_DURABILITY_HIT]
        assert wear["item_id"] == armor
        assert wear["current_hits"] == 8


async def compatibility(server, caplog):
    cases = [
        ("saved", "fixture_quay", True, True),
        ("failed", "fixture_quay", True, False),
        (None, "fixture_quay", True, True),
        ("mismatch", None, True, False),
        ("missing", "fixture_quay", False, False),
        (None, "fixture_quay", False, False),
        (None, None, True, True),
        (None, None, False, False),
    ]
    for state, location, history, recap in cases:
        async with RecapHarness(server, location="fixture_quay") as harness:
            pid = await harness.player(location=location)
            await seed(pid, "saved" if state in ("mismatch", "missing") else state, row=history)
            if state == "mismatch":
                await db_mutations.save_session_summary(pid, "different", {"summary": STALE, "session_id": "older"})
            caplog.clear()
            with patch("session_outcome.asyncio.sleep", wraps=asyncio.sleep) as sleep:
                job = await harness.start(pid)
                sd = await job.wait()
            # There is no predecessor polling for an already terminal or absent record.
            assert not any(call.args == (0.05,) for call in sleep.call_args_list)
            assert (STALE in job.greetings[0]) == recap
            assert "Key events" not in job.greetings[0]
            returning = bool(location or history)
            assert ("returns to the world" in job.greetings[0]) == returning
            assert sd.location_id == (location or "fixture_quay")
            assert any("Recap skipped" in r.getMessage() for r in caplog.records) == (
                state in ("failed", "mismatch", "missing")
            )


async def early_close(server):
    for create, beat in ((False, "complete"), (True, 3)):
        async with RecapHarness(server, location="fixture_quay") as harness:
            pid = await harness.player(create=create, beat=beat)
            with patch("session_outcome.asyncio.sleep", wraps=asyncio.sleep) as sleep:
                job = await harness.start(pid)
                sd = await job.wait()
            assert not any(call.args == (0.05,) for call in sleep.call_args_list)
            assert job.started_agent == ("PrologueAgent" if not create else "GuidedSceneAgent")
            assert sd.background is None
            # A server-dispatched room still mapped to this player is a shutdown, not a takeover.
            redis = await db.get_redis()
            await redis.set(f"player_room:{pid}", job.room_name, ex=60)
            with patch("session_end.generate_session_summary", side_effect=AssertionError("no gameplay summary")):
                await job.delete_room()
                async with asyncio.timeout(35):
                    await asyncio.shield(job.task)
            assert await outcome(pid) == {"session_id": sd.session_id, "state": "failed"}
            assert await db_quest_queries.get_last_session_summary(pid) is None
            reason = await (await db.get_pool()).fetchval(
                "SELECT end_reason FROM sessions WHERE session_id = $1", sd.session_id
            )
            assert reason == "job_shutdown"
            await (await db.get_redis()).delete(f"player_room:{pid}")


async def admit_guest(job, sd, identity):
    assert sd.multiplayer_owner is not None
    lifecycle = sd.multiplayer_owner.lifecycle
    room = await join(job, identity)
    try:
        await wait_until(lambda: lifecycle.current_generation(identity) is not None)
        assert await lifecycle.authorize(identity) is not None
    except BaseException:
        await aclose_room(room)
        raise
    return room


async def guest_recap(server):
    async with RecapHarness(server, location="fixture_quay") as harness:
        host, guest = await harness.player(), await harness.player()
        await seed(guest, "saved")
        job = await harness.start(host)
        sd = await job.wait()

        async def departure(leaver, room):
            try:
                sd.departing_player_id = leaver
                with patch("room_admin.remove_player"):
                    await run_guest_departure(sd, leaver, job.episode.session)
            finally:
                await aclose_room(room)

        await departure(guest, await admit_guest(job, sd, guest))
        assert await outcome(guest) == {"session_id": sd.session_id, "state": "saved"}
        solo = await harness.start(guest)
        await solo.wait()
        assert FRESH in solo.greetings[0]
        await departure(guest, await admit_guest(job, sd, guest))
        current = await outcome(guest)
        assert current is not None and current["session_id"] == solo.episode.session.userdata.session_id
        promoted = await harness.player()
        await seed(promoted, "saved")
        promoted_room = await admit_guest(job, sd, promoted)
        try:
            sd.departing_player_id = host
            with patch("room_admin.remove_player"):
                await run_guest_departure(sd, host, job.episode.session)
        finally:
            await aclose_room(promoted_room)
        await job.delete_room()
        async with asyncio.timeout(35):
            await asyncio.shield(job.task)
        assert await outcome(promoted) == {"session_id": sd.session_id, "state": "saved"}
        returning = await harness.start(promoted)
        await returning.wait()
        assert FRESH in returning.greetings[0]


async def startup_failures(server):
    import pytest

    async with RecapHarness(server, location="fixture_quay") as harness:
        pid = await harness.player()
        resolve = session_outcome.resolve_predecessor

        async def interrupted(player):
            predecessor = await resolve(player)
            await seed(player, "live", "third-owner", row=False)
            return predecessor

        with patch("session_outcome.resolve_predecessor", side_effect=interrupted):
            job = await harness.start(pid)
            with pytest.raises(RuntimeError, match="owner changed"):
                await job.wait()
        assert await outcome(pid) == {"session_id": "third-owner", "state": "live"}

    async with RecapHarness(server, location="fixture_quay") as harness:
        pid = await harness.player()
        with patch("session_hydration.hydrate_session_state", side_effect=RuntimeError("startup interrupted")):
            job = await harness.start(pid)
            with pytest.raises(RuntimeError, match="startup interrupted"):
                await job.wait()
        current = await outcome(pid)
        assert current is not None and current["state"] == "failed"
        row = await (await db.get_pool()).fetchrow(
            "SELECT ended_at, end_reason FROM sessions WHERE session_id = $1", current["session_id"]
        )
        assert row["ended_at"] is not None and row["end_reason"] == "startup_failed"


async def test_abandoned_dispatch_exits(livekit_server, reset_db_pool):
    """A dispatch whose room the server no longer names for the player ends its job."""
    server = livekit_server

    async def finished_quietly(job):
        async with asyncio.timeout(25):
            await job.ready.wait()
        assert job.error is None
        assert job.started_agent == ""
        async with asyncio.timeout(5):
            await asyncio.shield(job.task)

    redis = await db.get_redis()
    async with RecapHarness(server, location="fixture_quay") as harness:
        pid = await harness.player()
        await seed(pid, "saved")
        await redis.set(f"player_room:{pid}", "newer-room", ex=7200)
        await finished_quietly(await harness.start(pid))
        assert await outcome(pid) == {"session_id": "older", "state": "saved"}
        assert await (await db.get_pool()).fetchval("SELECT count(*) FROM sessions WHERE host_player_id = $1", pid) == 0

    async with RecapHarness(server, location="fixture_quay") as harness:
        pid = await harness.player()
        await seed(pid, "live")
        job = await harness.start(pid)
        await redis.set(f"player_room:{pid}", "newer-room", ex=7200)
        await seed(pid, "live", "newer-session", row=False)
        await finished_quietly(job)
        assert await outcome(pid) == {"session_id": "newer-session", "state": "live"}
        assert await (await db.get_pool()).fetchval("SELECT count(*) FROM sessions WHERE host_player_id = $1", pid) == 0


async def test_fresh_recap(livekit_server, reset_db_pool, caplog):
    for failure in (None, "generation", "save", "timeout"):
        await overlapping(livekit_server, caplog, failure)
    await compatibility(livekit_server, caplog)
    await early_close(livekit_server)
    await guest_recap(livekit_server)
    await startup_failures(livekit_server)


@pytest.mark.parametrize("promoted", [False, True])
@pytest.mark.parametrize("failure", ["generation", "save"])
async def test_failed_guest_reentry_skips_old_recap(livekit_server, reset_db_pool, caplog, promoted, failure):
    from session_end import run_session_end

    async with RecapHarness(livekit_server, location="fixture_quay") as harness:
        host, guest = await harness.player(), await harness.player()
        await seed(guest, "saved")
        job = await harness.start(host)
        sd = await job.wait()
        guest_room = await admit_guest(job, sd, guest)
        try:
            if promoted:
                sd.departing_player_id = host
                with patch("room_admin.remove_player"):
                    await run_guest_departure(sd, host, job.episode.session)
            else:
                sd.departing_player_id = guest
            target = (
                "session_end.generate_session_summary"
                if failure == "generation"
                else "db_mutations.save_session_summary"
            )
            with patch("room_admin.remove_player"), patch(target, side_effect=RuntimeError("injected guest failure")):
                with pytest.raises(RuntimeError, match="injected guest failure"):
                    if promoted:
                        await run_session_end(sd)
                    else:
                        await run_guest_departure(sd, guest, job.episode.session)
        finally:
            await aclose_room(guest_room)
        assert await outcome(guest) == {"session_id": sd.session_id, "state": "failed"}
        caplog.clear()
        returning = await harness.start(guest)
        await returning.wait()
        assert STALE not in returning.greetings[0] and FRESH not in returning.greetings[0]
        assert any(r.levelno == logging.WARNING and "failed" in r.getMessage() for r in caplog.records)


async def session_end_reason(pid):
    return await (await db.get_pool()).fetchval("SELECT end_reason FROM sessions WHERE host_player_id=$1", pid)


async def test_startup_failure_after_a_close_event_keeps_its_reason(livekit_server, reset_db_pool):
    async with RecapHarness(livekit_server, location="fixture_quay") as harness:
        pid = await harness.player()

        async def broken(session, *_a, **_k):
            await session.aclose()
            await asyncio.sleep(0.3)
            raise RuntimeError("greeting failed")

        with patch("agent.deliver_speech", side_effect=broken):
            job = await harness.start(pid)
            with pytest.raises(RuntimeError, match="greeting failed"):
                await job.wait()
        assert await session_end_reason(pid) == "startup_failed"


async def test_cancelled_recap_marks_the_outcome_failed(livekit_server, reset_db_pool):
    async with RecapHarness(livekit_server, location="fixture_quay") as harness:
        pid = await harness.player()
        job = await harness.start(pid)
        sd = await job.wait()
        entered = asyncio.Event()

        async def hang(*_a, **_k):
            entered.set()
            await asyncio.Event().wait()

        with patch("session_end.generate_session_summary", side_effect=hang):
            await send(job.player)
            async with asyncio.timeout(15):
                await entered.wait()
            task = sd.session_end_task
            assert task is not None
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        assert await outcome(pid) == {"session_id": sd.session_id, "state": "failed"}
        assert await session_end_reason(pid) == "player_leave"
