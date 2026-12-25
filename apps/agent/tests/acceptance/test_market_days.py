# proof-family: operations
"""Market lifecycle observations from the registered world process."""

from datetime import datetime, timedelta
from pathlib import Path

import pytest
from acceptance._world_loop_harness import STEP, Harness, completed
from acceptance.market_loop_fixtures import (
    BANDITS,
    CRAGS,
    DAY,
    FIRST,
    ISLE,
    JOB,
    advance,
    dawn,
    edit_clock,
    market,
    news,
    occurrences,
    publish,
    start,
)
from acceptance.market_loop_fixtures import authored_release as authored_release
from acceptance.market_loop_fixtures import loop as loop


async def test_market_lifecycle(loop: Harness, authored_release: Path) -> None:
    await publish(loop, authored_release, market(BANDITS))
    prior = FIRST - STEP
    await loop.seed(prior, JOB)
    child = await start(loop, prior)
    expected = []
    transitions = {
        1: ("active", "Spindle Isle. The carts have stopped."),
        4: ("recovering", "Spindle Isle. The carts are rolling again."),
        6: ("over", "Fixture Market Bandits has ended in Spindle Isle."),
    }
    for day in range(1, 7):
        at = dawn(day)
        await advance(child, prior, at)
        if day in transitions:
            phase, description = transitions[day]
            expected.append(
                (
                    BANDITS,
                    at,
                    {
                        "type": "economic",
                        "name": "Fixture Market Bandits",
                        "region": ISLE,
                        "phase": phase,
                        "description": description,
                    },
                )
            )
        assert await news(loop) == expected
        prior = at
    await advance(child, prior, prior + STEP)
    assert await news(loop) == expected
    assert [row[:5] for row in await occurrences(loop)] == [(BANDITS, ISLE, 1, 3, 2)]


async def test_restart_replays_missed_dawns(loop: Harness, authored_release: Path) -> None:
    short = market("short_market", once=True, active_min_days=1, active_max_days=1)
    long = market("long_market", once=True, active_min_days=4, active_max_days=4)
    bandits = market(BANDITS, regions=[ISLE, CRAGS], daily_chance=0.4, active_min_days=2, active_max_days=3)
    await publish(loop, authored_release, short, long, bandits)
    prior = FIRST - STEP

    async def run(*, restart: bool) -> tuple[list[tuple], list[tuple]]:
        await loop.seed(prior, JOB)
        child = await start(loop, dawn(2))
        await completed(child, JOB, dawn(2), ticks=(dawn(2) - prior) // STEP)
        if restart:
            await child.close()
            child = await start(loop, dawn(7))
            await completed(child, JOB, dawn(7), ticks=5 * DAY // STEP)
        else:
            for day in range(3, 8):
                await advance(child, dawn(day - 1), dawn(day))
        await child.close()
        return await occurrences(loop), await news(loop)

    continuous = await run(restart=False)
    await loop.db.execute("TRUNCATE public.market_events, public.world_events_log, public.world_tick_watermarks")
    restarted = await run(restart=True)
    assert restarted == continuous
    saved, history = restarted
    assert [row[:5] for row in saved if row[0] == BANDITS and row[2] <= 5] == [(BANDITS, ISLE, 3, 2, 2)]
    assert [(event, at, data["phase"]) for event, at, data in history if data["phase"] == "over"] == [
        ("short_market", dawn(4), "over"),
        (BANDITS, dawn(7), "over"),
        ("long_market", dawn(7), "over"),
    ]


async def test_missed_dawns_and_running_worker_use_live_release(loop: Harness, authored_release: Path) -> None:
    await publish(loop, authored_release, market(BANDITS, daily_chance=0))
    prior = FIRST - STEP
    await loop.seed(prior, JOB)
    child = await start(loop, FIRST)
    await completed(child, JOB, FIRST)
    await child.close()
    assert await news(loop) == []

    await publish(loop, authored_release, market(BANDITS, once=True, active_line="The road is closed."))
    child = await start(loop, dawn(3))
    await completed(child, JOB, dawn(3), ticks=2 * DAY // STEP)
    [(event_id, at, payload)] = await news(loop)
    assert (event_id, at, payload["description"]) == (BANDITS, dawn(2), "Spindle Isle. The road is closed.")

    edit_clock(authored_release, season_length_days=1)
    await publish(
        loop,
        authored_release,
        market(BANDITS, once=True),
        market("winter_market", seasons=["winter"], active_line="Ice grips the bridge."),
    )
    await advance(child, dawn(3), dawn(4))
    assert [(event, at, data["description"]) for event, at, data in await news(loop) if event == "winter_market"] == [
        ("winter_market", dawn(4), "Spindle Isle. Ice grips the bridge.")
    ]


async def test_dependency_duration_is_capped_and_short_roll_is_preserved(loop: Harness, authored_release: Path) -> None:
    edit_clock(authored_release, season_length_days=3)
    parent = market("z_bandits", active_min_days=4, active_max_days=4)
    await publish(
        loop,
        authored_release,
        market("a_disruption", regions=[CRAGS, ISLE], during=parent["id"], active_min_days=7, active_max_days=7),
        market("b_short_road", during=parent["id"], active_min_days=1, active_max_days=1),
        market("c_late_road", during=parent["id"], seasons=["summer"]),
        parent,
    )
    prior = FIRST - STEP
    await loop.seed(prior, JOB)
    child = await start(loop, dawn(6))
    await completed(child, JOB, dawn(6), ticks=(dawn(6) - prior) // STEP)
    assert [row[:5] for row in await occurrences(loop)] == [
        ("a_disruption", ISLE, 1, 4, 2),
        ("b_short_road", ISLE, 1, 1, 2),
        ("z_bandits", ISLE, 1, 4, 2),
        ("c_late_road", ISLE, 4, 1, 2),
    ]
    assert [(event, at) for event, at, data in await news(loop) if data["phase"] == "recovering"] == [
        ("b_short_road", dawn(2)),
        ("a_disruption", dawn(5)),
        ("c_late_road", dawn(5)),
        ("z_bandits", dawn(5)),
    ]


async def test_chance_cooldown_once_season_and_parent_phase(loop: Harness, authored_release: Path) -> None:
    parent = market("parent_market", regions=[ISLE, CRAGS], active_min_days=1, active_max_days=1, cooldown_days=0)
    await publish(
        loop,
        authored_release,
        parent,
        market("never_market", daily_chance=0),
        market("once_market", once=True, regions=[ISLE, CRAGS], cooldown_days=0),
        market("cooling_market", active_min_days=1, active_max_days=1, cooldown_days=2),
        market("summer_market", seasons=["summer"]),
        market("summer_child", during=parent["id"], seasons=["summer"]),
    )
    prior = FIRST - STEP
    await loop.seed(prior, JOB)
    child = await start(loop, dawn(5))
    await completed(child, JOB, dawn(5), ticks=(dawn(5) - prior) // STEP)
    await child.close()
    child = await start(loop, dawn(10))
    await completed(child, JOB, dawn(10), ticks=5 * DAY // STEP)
    starts: dict[str, list[tuple[str, int]]] = {}
    for event, region, day, *_ in await occurrences(loop):
        starts.setdefault(event, []).append((region, day))
    assert starts == {
        "cooling_market": [(ISLE, 1), (ISLE, 6)],
        "once_market": [(CRAGS, 1)],
        "parent_market": [(region, day) for day in (1, 4, 7, 10) for region in (CRAGS, ISLE)],
        "summer_market": [(ISLE, 8)],
        "summer_child": [(ISLE, 10)],
    }
    assert [
        data["phase"]
        for event, at, data in await news(loop)
        if event == parent["id"] and at == dawn(4) and data["region"] == ISLE
    ] == [
        "over",
        "active",
    ]


async def test_lifecycle_survives_template_edits_and_retirement(loop: Harness, authored_release: Path) -> None:
    other = "retiring_market"
    await publish(loop, authored_release, market(BANDITS), market(other, cooldown_days=0))
    prior = FIRST - STEP
    await loop.seed(prior, JOB)
    child = await start(loop, FIRST)
    await completed(child, JOB, FIRST)
    original = await occurrences(loop)

    edited = market(
        BANDITS,
        active_min_days=1,
        active_max_days=1,
        recovery_days=4,
        cooldown_days=1,
        multipliers={"travel": 2},
        active_line="Shops are closed.",
        recovery_line="Shops are reopening.",
    )
    edited["name"] = "Closed Shops"
    await publish(loop, authored_release, edited, {**market(other, cooldown_days=0), "retired": {}})
    await advance(child, FIRST, dawn(7))
    saved = await occurrences(loop)
    assert saved[:2] == original
    assert saved[2:] == [
        (
            BANDITS,
            ISLE,
            7,
            1,
            4,
            {
                "name": "Closed Shops",
                "region_name": "Spindle Isle",
                "multipliers": {"travel": 2},
                "active_line": "Shops are closed.",
                "recovery_line": "Shops are reopening.",
            },
        )
    ]
    assert [(event, at, data["description"]) for event, at, data in (await news(loop))[2:]] == [
        (BANDITS, dawn(4), "Spindle Isle. The carts are rolling again."),
        (other, dawn(4), "Spindle Isle. The carts are rolling again."),
        (BANDITS, dawn(6), "Fixture Market Bandits has ended in Spindle Isle."),
        (other, dawn(6), "Retiring Market has ended in Spindle Isle."),
        (BANDITS, dawn(7), "Spindle Isle. Shops are closed."),
    ]


async def test_watermark_failure_rolls_back_both_writes(loop: Harness, authored_release: Path) -> None:
    await publish(loop, authored_release, market(BANDITS))
    prior = FIRST - STEP
    await loop.seed(prior, JOB)
    await loop.db.execute("""
        CREATE FUNCTION reject_market_commit() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF NEW.job_name = 'market_events'
               AND EXISTS (SELECT FROM public.market_events)
               AND EXISTS (SELECT FROM public.world_events_log) THEN
                RAISE EXCEPTION 'intentional rollback';
            END IF;
            RETURN NEW;
        END $$;
        CREATE TRIGGER reject_market_commit BEFORE UPDATE ON public.world_tick_watermarks
            FOR EACH ROW EXECUTE FUNCTION reject_market_commit();
    """)
    child = await start(loop, FIRST)
    await child.wait(lambda row: row.get("message") == f"World job {JOB} failure_count=1: RaiseError")
    await child.wait(lambda row: row.get("event") == "job_run" and row["job"] == JOB and row["outcome"] == "failed")
    watermark = "SELECT last_completed_at FROM public.world_tick_watermarks WHERE job_name = $1"
    assert await loop.db.fetchval(watermark, JOB) == prior
    assert await occurrences(loop) == []
    assert await news(loop) == []

    await loop.db.execute("DROP TRIGGER reject_market_commit ON public.world_tick_watermarks")
    await advance(child, prior, FIRST + STEP)
    assert await loop.db.fetchval(watermark, JOB) == FIRST + STEP
    assert [row[:5] for row in await occurrences(loop)] == [(BANDITS, ISLE, 1, 3, 2)]
    assert [(event, at, data["phase"]) for event, at, data in await news(loop)] == [(BANDITS, FIRST, "active")]


async def test_world_news_reads_recent_dawn_description(
    loop: Harness, authored_release: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import world_news
    from world_loop_worker import JOBS

    now = await loop.db.fetchval("SELECT now()")
    assert isinstance(now, datetime)
    recent = JOBS[0].boundary(now) - STEP
    day = timedelta(hours=12)
    edit_clock(
        authored_release,
        epoch=(recent - 2 * day - timedelta(hours=2, minutes=30)).isoformat(),
        day_length_hours=12,
        season_length_days=1,
    )
    await publish(
        loop,
        authored_release,
        market("old_market", once=True, active_line="No barges are coming."),
        market(
            "salt_market",
            seasons=["summer"],
            active_min_days=1,
            active_max_days=1,
            active_line="Salt is scarce.",
            recovery_line="Salt barges are sailing again.",
        ),
        market("recent_market", seasons=["autumn"], active_line="Flour sacks are running low."),
    )
    prior = recent - 2 * day - STEP
    await loop.seed(prior, JOB)
    child = await start(loop, recent)
    await completed(child, JOB, recent, ticks=(recent - prior) // STEP)
    [old, active, recovery, current] = await news(loop)
    assert (old[1], active[1], recovery[1], current[1]) == (recent - 2 * day, recent - day, recent, recent)
    assert active[0] == recovery[0] == "salt_market"
    assert recovery[2]["description"] == "Spindle Isle. Salt barges are sailing again."
    assert current[2]["description"] == "Spindle Isle. Flour sacks are running low."

    class PromptCaptured(Exception):
        pass

    async def capture(*, messages: list[dict], **_kwargs: object) -> None:
        prompt = messages[0]["content"]
        assert current[2]["description"] in prompt
        assert recovery[2]["description"] in prompt
        assert old[2]["description"] not in prompt
        assert active[2]["description"] not in prompt
        raise PromptCaptured

    monkeypatch.setattr(world_news._client.messages, "create", capture)
    with pytest.raises(PromptCaptured):
        await world_news.generate_world_news("market_news_reader")
