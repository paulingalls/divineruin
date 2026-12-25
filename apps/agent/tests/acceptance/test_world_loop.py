"""World scheduler behavior through its process and PostgreSQL boundaries."""

import asyncio
import signal
from datetime import datetime, timedelta

import pytest
from acceptance._world_loop_harness import STEP, B, Child, Harness, completed
from acceptance._world_loop_harness import world as world
from acceptance.market_loop_fixtures import authored_release as authored_release
from acceptance.market_loop_fixtures import loop as loop
from acceptance.release_snapshot_fixtures import apply


async def compete(
    world: Harness, holder: Child, other: Child, job: str, end: datetime, ticks: int, *, rival_after: int = 0
) -> None:
    # Neither callback holds a row lock at the rendezvous. The session lock must exclude the second writer.
    await holder.wait(lambda row: row.get("event") == "before" and row["job"] == job)
    rival = await other.wait(lambda row: row.get("event") in ("standing_by", "before"), after=rival_after)
    await holder.send(release=True)
    if rival["event"] == "before":
        await other.send(release=True)
        await completed(other, job, end)
    await completed(holder, job, end)
    assert (await world.state(job))[:2] == (ticks, end)
    assert not any(row["span_end"] == end.isoformat() for row in other.events("job_run"))


async def test_one_holder_across_boundaries_and_kill_takeover(world: Harness) -> None:
    job = world.jobs[0]
    await world.seed(B, job)
    holder = await world.start(B + STEP, jobs=[job], before=job)
    other = await world.start(B + STEP, jobs=[job], before=job)
    # Either child can win at startup. Establish the holder before checking the competitor.
    first = await holder.wait(lambda row: row.get("event") in ("lock_acquired", "standing_by", "before"))
    if first["event"] == "standing_by":
        holder, other = other, holder
    await compete(world, holder, other, job, B + STEP, 1)

    await holder.turn(B + 2 * STEP)
    await other.turn(B + 2 * STEP)
    await completed(holder, job, B + 2 * STEP)
    previous = await world.state(job, ticks=2, boundary=B + 2 * STEP)
    await holder.turn(B + 3 * STEP, after=job)
    await holder.wait(lambda row: row.get("event") == "after")
    await other.turn(B + 3 * STEP)
    assert await world.state(job) == previous
    assert not other.events("job_run")
    holder.process.kill()
    await holder.exit(-signal.SIGKILL)
    await completed(other, job, B + 3 * STEP)
    latest = await world.state(job, ticks=3, boundary=B + 3 * STEP)
    assert latest[2] is not None and previous[2] is not None
    assert latest[2] > previous[2]
    assert len(other.events("standing_by")) == 1


async def test_killed_partial_pass_restarts_only_uncommitted_job(world: Harness) -> None:
    a, b = world.jobs
    await world.seed(B)
    old_b = await world.state(b)
    holder = await world.start(B + STEP, after=b)
    await holder.wait(lambda row: row.get("event") == "after" and row["job"] == b)
    committed_a = await world.state(a, ticks=1, boundary=B + STEP)
    assert await world.state(b) == old_b
    holder.process.kill()
    await holder.exit(-signal.SIGKILL)

    restart = await world.start(B + STEP)
    await completed(restart, b, B + STEP)
    await world.state(b, ticks=1, boundary=B + STEP)
    assert await world.state(a) == committed_a
    assert [row["job"] for row in restart.events("job_run")] == [b]
    assert not any("Future watermark" in row.get("message", "") for row in restart.events())


async def test_consolidated_catch_up_stays_on_grid(world: Harness) -> None:
    lag = timedelta(seconds=37)
    await world.seed(B - 18 * STEP)
    child = await world.start(B + lag)
    for job in world.jobs:
        row = await completed(child, job, B, ticks=18)
        assert row["span_start"] == (B - 18 * STEP).isoformat()
        assert row["lag"] == 37
        assert row["duration"] >= 0
        await world.state(job, ticks=18, boundary=B)
    assert (await child.wait(lambda row: row.get("event") == "catch_up"))["jobs"] == world.jobs
    await child.turn(B + STEP + lag)
    for job in world.jobs:
        await completed(child, job, B + STEP)
        await world.state(job, ticks=19, boundary=B + STEP)
    assert len(child.events("catch_up")) == 1
    assert len(child.events("job_run")) == 4


async def test_failed_job_rolls_back_and_retries_the_whole_span(world: Harness) -> None:
    a, b = world.jobs
    await world.seed(B)
    old_a = await world.state(a)
    child = await world.start(B + STEP, fail=a)
    failure = await child.wait(lambda row: "failure_count=1" in row.get("message", ""))
    assert failure["service"] == "world"
    assert failure["message"] == f"World job {a} failure_count=1: ValueError"
    assert failure["stack"]
    assert "world_loop_private_exception_probe" not in "".join(child.lines)
    await completed(child, b, B + STEP)
    await world.state(b, ticks=1, boundary=B + STEP)
    assert await world.state(a) == old_a
    await asyncio.sleep(2.2)
    assert sum("failure_count=" in row.get("message", "") for row in child.events()) == 1

    await child.turn(B + 2 * STEP)
    retry = await completed(child, a, B + 2 * STEP, ticks=2)
    assert retry["span_start"] == B.isoformat()
    assert retry["failure_count"] == 1
    await completed(child, b, B + 2 * STEP)
    for job in world.jobs:
        await world.state(job, ticks=2, boundary=B + 2 * STEP)


async def test_connection_loss_reacquires_before_more_work(world: Harness) -> None:
    job = world.jobs[0]
    await world.seed(B, job)
    old = await world.state(job)
    holder = await world.start(B + STEP, jobs=[job], after=job)
    paused = await holder.wait(lambda row: row.get("event") == "after")
    other = await world.start(B + STEP, jobs=[job])
    await other.wait(lambda row: row.get("event") == "standing_by")
    assert await world.state(job) == old
    assert await world.db.fetchval("SELECT pg_terminate_backend($1)", paused["pid"])
    await completed(other, job, B + STEP)
    await world.state(job, ticks=1, boundary=B + STEP)
    await other.turn(B + 2 * STEP, before=job)
    await other.wait(lambda row: row.get("event") == "before")

    start = len(holder.events())
    await holder.turn(B + 2 * STEP, before=job)
    await holder.send(release=True)
    await holder.wait(lambda row: "World lock connection lost" in row.get("message", ""))
    await compete(world, other, holder, job, B + 2 * STEP, 2, rival_after=start)
    prior_runs = [row for child in (holder, other) for row in child.events("job_run")]
    assert len(prior_runs) == 2

    other.process.send_signal(signal.SIGTERM)
    await other.exit(0)
    await holder.turn(B + 3 * STEP)
    await completed(holder, job, B + 3 * STEP)
    await world.state(job, ticks=3, boundary=B + 3 * STEP)


@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGINT])
async def test_signal_finishes_job_and_releases_lock(world: Harness, sig: signal.Signals) -> None:
    a, b = world.jobs
    await world.seed(B)
    holder = await world.start(B + STEP, after=a)
    await holder.wait(lambda row: row.get("event") == "after" and row["job"] == a)
    departing = await world.start(B + STEP)
    await departing.wait(lambda row: row.get("event") == "standing_by")
    departing.process.send_signal(sig)
    await departing.exit(0)
    assert not departing.events("job_run")

    standby = await world.start(B + STEP)
    await standby.wait(lambda row: row.get("event") == "standing_by")
    assert (await world.state(a))[:2] == (0, B)
    holder.process.send_signal(sig)
    await holder.send(release=True)
    await holder.exit(0)
    assert [row["job"] for row in holder.events("job_run")] == [a]
    await completed(standby, b, B + STEP)
    assert [row["job"] for row in standby.events("job_run")] == [b]
    for job in world.jobs:
        await world.state(job, ticks=1, boundary=B + STEP)


async def test_duplicate_job_names_refuse_startup(world: Harness) -> None:
    job = world.jobs[0]
    child = await world.start(B, jobs=[job, job])
    await child.exit(1)
    assert any("World jobs require unique names" in line for line in child.lines)


async def test_empty_watermarks_start_at_current_grid_boundary(world: Harness) -> None:
    child = await world.start(B + timedelta(seconds=37))
    for job in world.jobs:
        await world.state(job, ticks=0, boundary=B)
    assert not child.events("job_run")
    await child.turn(B + STEP - timedelta(seconds=1))
    # Give the polling process time to observe the instant immediately before the boundary.
    await asyncio.sleep(1.2)
    assert not child.events("job_run")
    await child.turn(B + STEP)
    for job in world.jobs:
        await completed(child, job, B + STEP)
        await world.state(job, ticks=1, boundary=B + STEP)


async def test_future_watermark_is_preserved_across_clock_correction(world: Harness) -> None:
    a, b = world.jobs
    future = B + timedelta(microseconds=1)
    await world.seed(future, a)
    await world.seed(B - STEP, b)
    old = await world.state(a)
    child = await world.start(B)
    for watermark, at in ((future, B), (B + STEP, B)):
        error = await child.wait(
            lambda row, w=watermark, t=at: row.get("message", "").startswith(
                f"Future watermark for {a}: stored={w.isoformat()} now={t.isoformat()}"
            )
        )
        assert error["service"] == "world"
        assert error["stack"]
        if watermark == future:
            await completed(child, b, B)
            assert await world.state(a) == old
            await child.turn(B + STEP)
            await completed(child, a, B + STEP)
            await completed(child, b, B + STEP)
            old = await world.state(a, ticks=1, boundary=B + STEP)
            assert len([row for row in child.events() if "Future watermark" in row.get("message", "")]) == 1
            await child.turn(B)
    assert await world.state(a) == old
    await child.turn(B + 2 * STEP)
    await completed(child, a, B + 2 * STEP)
    await world.state(a, ticks=2, boundary=B + 2 * STEP)


async def test_blocked_job_times_out_during_shutdown(world: Harness) -> None:
    a, b = world.jobs
    await world.seed(B)
    old = await world.state(a)
    async with world.db.transaction():
        await world.db.fetchval("SELECT ticks FROM world_loop_test_counter WHERE name = $1 FOR UPDATE", a)
        holder = await world.start(B + STEP, before=a)
        await holder.wait(lambda row: row.get("event") == "before")
        holder.process.send_signal(signal.SIGTERM)
        await holder.send(release=True)
        error = await holder.wait(lambda row: row.get("message", "").endswith("LockNotAvailableError"))
        assert error["message"] == f"World job {a} failure_count=1: LockNotAvailableError"
        await holder.exit(0)
        assert await world.state(a) == old
        assert (await world.state(b))[:2] == (0, B)
    retry = await world.start(B + 2 * STEP)
    for job in world.jobs:
        await completed(retry, job, B + 2 * STEP, ticks=2)
        await world.state(job, ticks=2, boundary=B + 2 * STEP)


async def test_production_worker_registers_corruption(loop: Harness) -> None:
    await apply(loop.dsn)
    child = await loop.start(B, production_jobs=True)
    running = await child.wait(lambda row: row.get("event") == "loop_running")
    assert {"gathering_respawn", "market_events", "corruption"} <= set(running["jobs"])
