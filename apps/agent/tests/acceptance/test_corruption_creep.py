# proof-family: operations
"""Regional drift through checked releases, the world process and its readers."""

from datetime import datetime
from decimal import Decimal
from pathlib import Path

import pytest
from acceptance._world_loop_harness import STEP, B, Harness, completed
from acceptance.content_plan_state import read_catalog, write_catalog
from acceptance.corruption_loop_fixtures import (
    CRAGS_RISE,
    ISLE_LATER,
    ISLE_RISE,
    JOB,
    crossing,
    drift,
    levels,
    release,
    turn,
)
from acceptance.market_loop_fixtures import CRAGS, ISLE, news
from acceptance.market_loop_fixtures import authored_release as authored_release
from acceptance.market_loop_fixtures import loop as loop
from acceptance.release_session_peer import release_session, tool

import world_news
from world_loop_corruption import run_corruption
from world_loop_worker import JOBS


async def test_catch_up_preserves_exact_levels_and_ordered_news(
    loop: Harness, authored_release: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    await release(
        loop,
        authored_release,
        **{
            ISLE: drift(3, 0.75, (6, ISLE_LATER, "The bells ring again."), (4, ISLE_RISE, "The bells sound clear.")),
            CRAGS: drift(3, 0.3, (4, CRAGS_RISE, "The Crags are quiet.")),
        },
    )
    now = await loop.db.fetchval("SELECT now()")
    assert isinstance(now, datetime)
    end = JOBS[0].boundary(now)
    since = end - 4 * STEP
    await loop.seed(since, JOB)
    child = await loop.start(since + STEP, production_jobs=True)
    await completed(child, JOB, since + STEP)
    for offset in range(2, 5):
        await turn(child, since + offset * STEP)
        assert (await levels(loop))[CRAGS] == Decimal("3") + offset * Decimal("0.3")
    await child.close()
    expected = [
        crossing(since + 2 * STEP, ISLE, ISLE_RISE),
        crossing(end, CRAGS, CRAGS_RISE),
        crossing(end, ISLE, ISLE_LATER),
    ]
    assert await levels(loop) == {ISLE: Decimal("6"), CRAGS: Decimal("4.2")}
    assert await news(loop) == expected

    await loop.db.execute("DELETE FROM public.region_state; DELETE FROM public.world_events_log")
    await loop.db.execute("DELETE FROM public.world_tick_watermarks WHERE job_name = $1", JOB)
    await loop.seed(since, JOB)
    child = await loop.start(end, production_jobs=True)
    await completed(child, JOB, end, ticks=4)
    assert await levels(loop) == {ISLE: Decimal("6"), CRAGS: Decimal("4.2")}
    assert await news(loop) == expected

    class PromptCaptured(Exception):
        pass

    async def capture(*, messages: list[dict], **_kwargs: object) -> None:
        prompt = messages[0]["content"]
        assert ISLE_LATER in prompt
        assert CRAGS_RISE in prompt
        assert ISLE_RISE not in prompt
        raise PromptCaptured

    monkeypatch.setattr(world_news._client.messages, "create", capture)
    with pytest.raises(PromptCaptured):
        await world_news.generate_world_news("corruption_news_reader")


async def test_clamp_and_fall_only_below_threshold(loop: Harness, authored_release: Path) -> None:
    crest = "A groan hangs over Spindle Isle."
    first = "The Crags' rumble fades."
    last = "The Crags lie quiet."
    await release(
        loop,
        authored_release,
        **{
            ISLE: drift(9, 0.5, (10, crest, "Spindle Isle's groan fades.")),
            CRAGS: drift(2, -1, (0.5, "The Crags hum.", last), (1, "The Crags rumble.", first)),
        },
    )
    await loop.seed(B, JOB)
    child = await loop.start(B + STEP, production_jobs=True)
    await completed(child, JOB, B + STEP)
    assert await levels(loop) == {ISLE: Decimal("9.5"), CRAGS: Decimal(1)}
    assert await news(loop) == []

    await turn(child, B + 2 * STEP)
    expected = [
        crossing(B + 2 * STEP, CRAGS, first),
        crossing(B + 2 * STEP, CRAGS, last),
        crossing(B + 2 * STEP, ISLE, crest),
    ]
    assert await levels(loop) == {ISLE: Decimal(10), CRAGS: Decimal(0)}
    assert await news(loop) == expected
    await turn(child, B + 5 * STEP, ticks=3)
    await turn(child, B + 6 * STEP)
    assert await levels(loop) == {ISLE: Decimal(10), CRAGS: Decimal(0)}
    assert await news(loop) == expected


async def test_rejects_out_of_range_restored_level(loop: Harness, authored_release: Path) -> None:
    await release(loop, authored_release, **{ISLE: drift(3, 0.5)})
    await loop.db.execute(
        """INSERT INTO public.region_state (region_id, data) VALUES ($1, '{"corruption": 12}')""", ISLE
    )
    with pytest.raises(ValueError, match=f"{ISLE}: stored corruption must be a number from 0 to 10"):
        await run_corruption(loop.db, B, B + STEP)
    assert await levels(loop) == {ISLE: Decimal(12)}


async def test_failed_watermark_rolls_back_level_and_news(loop: Harness, authored_release: Path) -> None:
    await release(loop, authored_release, **{ISLE: drift(3, 1, (4, ISLE_RISE, "The bells sound clear."))})
    await loop.seed(B, JOB)
    child = await loop.start(B + STEP, production_jobs=True)
    await completed(child, JOB, B + STEP)
    await child.close()
    clean = await levels(loop), await news(loop)
    assert clean == ({ISLE: Decimal(4)}, [crossing(B + STEP, ISLE, ISLE_RISE)])

    await loop.db.execute("DELETE FROM public.region_state; DELETE FROM public.world_events_log")
    await loop.db.execute("DELETE FROM public.world_tick_watermarks WHERE job_name = $1", JOB)
    await loop.seed(B, JOB)
    await loop.db.execute("""
        CREATE FUNCTION reject_corruption_commit() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF NEW.job_name = 'corruption'
               AND EXISTS (SELECT FROM public.region_state WHERE region_id = 'fixture_isle'
                           AND data->'corruption' = '4'::jsonb)
               AND EXISTS (SELECT FROM public.world_events_log WHERE event_id = 'regional_corruption'
                           AND timestamp = NEW.last_completed_at) THEN
                RAISE EXCEPTION 'intentional rollback after drift and report';
            END IF;
            RETURN NEW;
        END $$;
        CREATE TRIGGER reject_corruption_commit BEFORE UPDATE ON public.world_tick_watermarks
            FOR EACH ROW EXECUTE FUNCTION reject_corruption_commit();
    """)
    child = await loop.start(B + STEP, production_jobs=True)
    await child.wait(lambda row: row.get("message") == f"World job {JOB} failure_count=1: RaiseError")
    await child.wait(lambda row: row.get("event") == "job_run" and row["job"] == JOB and row["outcome"] == "failed")
    await child.close()
    watermark = "SELECT last_completed_at FROM public.world_tick_watermarks WHERE job_name = $1"
    assert await loop.db.fetchval(watermark, JOB) == B
    assert (await levels(loop), await news(loop)) == ({}, [])

    await loop.db.execute("DROP TRIGGER reject_corruption_commit ON public.world_tick_watermarks")
    child = await loop.start(B + STEP, production_jobs=True)
    await completed(child, JOB, B + STEP)
    assert (await levels(loop), await news(loop)) == clean


async def test_releases_change_rate_and_freeze_omitted_regions(loop: Harness, authored_release: Path) -> None:
    spare = "unused_moor"
    row = {"id": spare, "name": "Quiet", "gathering_dc": 10, "corruption": drift(1, -1)}
    regions = read_catalog(authored_release, "regions")
    write_catalog(authored_release, "regions", [*regions, row])
    await release(loop, authored_release, **{ISLE: None})
    await loop.db.execute("""INSERT INTO public.region_state (region_id, data) VALUES ($1, '{"tension": 2}')""", spare)
    await loop.seed(B, JOB)
    child = await loop.start(B + STEP, production_jobs=True)
    await completed(child, JOB, B + STEP)
    assert await levels(loop) == {spare: Decimal(0)}
    await child.close()

    await release(loop, authored_release, **{spare: drift(9, 0.5)})
    child = await loop.start(B + 3 * STEP, production_jobs=True)
    await completed(child, JOB, B + 3 * STEP, ticks=2)
    assert await levels(loop) == {spare: Decimal(1)}

    await release(loop, authored_release, **{spare: None})
    await turn(child, B + 4 * STEP)
    assert await levels(loop) == {spare: Decimal(1)}
    write_catalog(authored_release, "regions", [r for r in regions if r["id"] != spare])
    await release(loop, authored_release, **{ISLE: None})
    await turn(child, B + 5 * STEP)
    assert await levels(loop) == {spare: Decimal(1)}

    row["corruption"] = drift(8, 0.25)
    write_catalog(authored_release, "regions", [*regions, row])
    await release(loop, authored_release, **{ISLE: None})
    await turn(child, B + 6 * STEP)
    assert await levels(loop) == {spare: Decimal("1.25")}
    assert await loop.db.fetchval("SELECT data->>'tension' FROM public.region_state WHERE region_id=$1", spare) == "2"
    assert await news(loop) == []


async def test_arrival_uses_authored_location_corruption(
    loop: Harness, authored_release: Path, livekit_server: dict[str, str], tmp_path: Path
) -> None:
    await release(loop, authored_release, **{ISLE: drift(9, 0)})
    await loop.seed(B, JOB)
    child = await loop.start(B + STEP, production_jobs=True)
    await completed(child, JOB, B + STEP)
    assert await levels(loop) == {ISLE: Decimal(9)}
    async with release_session(livekit_server, tmp_path, "hollow", location="fixture_cave") as (peer, _):
        receipt = await tool(peer, "enter_location", location_id="fixture_cave")
    assert receipt["location"]["corruption_level"] == 2
