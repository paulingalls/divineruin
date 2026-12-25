# proof-family: merchant-sales
"""Market causes reach the DM through shipped content and live scenes."""

import json
from functools import partial

import asyncpg
import pytest
from _prompt_render_fixtures import text_instructions
from acceptance.first_episode_harness import episode, prepare_persisted_player, until
from pack_files import pack_file

import aethos_clock
import db_content_queries
from content_retirement import is_retired
from market_prices import regional_market
from world_loop_market import evaluate_dawn, ordered_templates, run_market_events

pytestmark = pytest.mark.pack_acceptance


def test_shipped_market_lines() -> None:
    events = {
        row["id"]: row
        for row in json.loads(pack_file("events.json").read_text())
        if row["type"] == "economic" and not is_retired(row)
    }
    regions = {row["id"]: row["name"] for row in json.loads(pack_file("regions.json").read_text())}
    templates = ordered_templates(
        {key: {**row, "market": {**row["market"], "daily_chance": 1}} for key, row in events.items()}
    )
    starts = list(evaluate_dawn(1, "autumn", templates, regions, {}, set()))
    assert events and {occurrence.event_id for occurrence, _ in starts} == events.keys()
    for occurrence, _ in starts:
        source = events[occurrence.event_id]
        for phase, day, key in (
            ("active", occurrence.start_day, "active_line"),
            ("recovering", occurrence.start_day + occurrence.active_days, "recovery_line"),
        ):
            (entry,) = regional_market([occurrence], day)
            assert entry == {"name": source["name"], "phase": phase, "line": source["market"][key]}
            line = entry["line"]
            assert line.strip() and "%" not in line and not any(char.isdigit() for char in line)


async def test_market_scene_at_start_and_arrival(livekit_server, reset_db_pool, tmp_path, set_aethos_clock) -> None:
    day = 24
    event_id = "disease_outbreak"
    events = json.loads(pack_file("events.json").read_text())
    source = next(row for row in events if row["id"] == event_id)
    line = source["market"]["active_line"]
    entry = {"name": source["name"], "phase": "active", "line": line}

    before, dawn = aethos_clock.aethos_dawn(day - 1), aethos_clock.aethos_dawn(day)
    conn = await asyncpg.connect(reset_db_pool)
    try:
        async with conn.transaction():
            await run_market_events(conn, before, dawn)
            rows = await conn.fetch("SELECT event_id, region_id FROM public.market_events WHERE start_day = $1", day)
            assert [tuple(row) for row in rows] == [(event_id, "greyvale")]

        set_aethos_clock(aethos_clock.dial_instant(day, 10 * 60))
        for start, destination in (
            ("greyvale_south_road", "millhaven"),
            ("millhaven", "greyvale_south_road"),
            ("accord_market_square", "accord_dockside"),
            ("greyvale_ruins_inner", "greyvale_ruins_entrance"),
        ):
            location = await db_content_queries.get_location(start)
            assert location is not None
            heading = f"CURRENT SCENE — {location['name']} (morning)"
            async with episode(
                livekit_server,
                tmp_path,
                prepare=partial(prepare_persisted_player, location=start),
                initial_agent="ExplorationAgent",
            ) as run:
                await until(lambda heading=heading, run=run: heading in text_instructions(run.session.current_agent))
                prompt = text_instructions(run.session.current_agent)
                blocks = [block for block in prompt.split("\n\n") if block.startswith("LOCAL MARKET")]
                if start == "millhaven":
                    assert blocks == [f"LOCAL MARKET\n{entry['name']} ({entry['phase']}): {line}"]
                else:
                    assert not blocks and line not in prompt, start
                scene = await run.command("move_player", {"destination_id": destination})
                assert scene["moved"] is True and scene["location"]["id"] == destination
                if destination == "millhaven":
                    assert scene["market"] == [entry]
                else:
                    assert "market" not in scene and line not in json.dumps(scene), destination
    finally:
        try:
            async with conn.transaction():
                await conn.execute(
                    "DELETE FROM public.market_events WHERE event_id = $1 AND region_id = 'greyvale' AND start_day = $2",
                    event_id,
                    day,
                )
                await conn.execute(
                    "DELETE FROM public.world_events_log WHERE event_id = $1 AND timestamp = $2",
                    event_id,
                    dawn,
                )
        finally:
            await conn.close()
