"""Start and report regional market occurrences inside the world-loop transaction."""

import json
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from graphlib import TopologicalSorter
from random import Random

import asyncpg

from aethos_clock import aethos_dawn, aethos_day, install_world_clock, season
from content_retirement import is_retired
from db_mutations import log_world_event
from market_phase import MarketPhase, Phase


@dataclass(frozen=True)
class Occurrence:
    event_id: str
    region_id: str
    start_day: int
    active_days: int
    recovery_days: int
    data: dict

    def on(self, day: int) -> MarketPhase:
        return MarketPhase(self.start_day, self.active_days, self.recovery_days, day)


def ordered_templates(events: dict[str, dict]) -> list[dict]:
    templates = {key: row for key, row in sorted(events.items()) if row["type"] == "economic" and not is_retired(row)}
    graph = {
        key: (parent,) if (parent := row["market"].get("during")) in templates else () for key, row in templates.items()
    }
    return [templates[key] for key in TopologicalSorter(graph).static_order()]


def _start(
    event: dict,
    region: str,
    day: int,
    current_season: str,
    latest: dict[tuple[str, str], Occurrence],
    seen: set[str],
    region_names: dict[str, str],
) -> Occurrence | None:
    event_id, market = event["id"], event["market"]
    if event["once"] and event_id in seen:
        return None
    if "seasons" in market and current_season not in market["seasons"]:
        return None
    previous = latest.get((event_id, region))
    if previous and day < previous.on(day).end_day + market["cooldown_days"]:
        return None
    cap = market["active_max_days"]
    if "during" in market:
        parent = latest.get((market["during"], region))
        if parent is None or not (cap := parent.on(day).active_remaining):
            return None

    # A candidate's draws must survive catch-up, restarts and catalog reordering.
    rng = Random(json.dumps([day, event_id, region]))
    if rng.random() >= market["daily_chance"]:
        return None
    days = min(cap, rng.randint(market["active_min_days"], market["active_max_days"]))
    return Occurrence(
        event_id,
        region,
        day,
        days,
        market["recovery_days"],
        {
            "name": event["name"],
            "region_name": region_names[region],
            "multipliers": market["multipliers"],
            "active_line": market["active_line"],
            "recovery_line": market["recovery_line"],
        },
    )


def evaluate_dawn(
    day: int,
    current_season: str,
    templates: list[dict],
    region_names: dict[str, str],
    latest: dict[tuple[str, str], Occurrence],
    seen: set[str],
) -> Iterator[tuple[Occurrence, Phase]]:
    for key in sorted(latest):
        occurrence = latest[key]
        phase = occurrence.on(day).phase
        if occurrence.on(day - 1).phase != phase:
            yield occurrence, phase
    for event in templates:
        for region in sorted(event["market"]["regions"]):
            if occurrence := _start(event, region, day, current_season, latest, seen, region_names):
                latest[occurrence.event_id, region] = occurrence
                seen.add(occurrence.event_id)
                yield occurrence, "active"


async def _log(conn: asyncpg.Connection, occurrence: Occurrence, phase: Phase, at: datetime) -> None:
    data = occurrence.data
    region = data["region_name"]
    if phase == "over":
        description = f"{data['name']} has ended in {region}."
    else:
        line = data["active_line" if phase == "active" else "recovery_line"]
        description = f"{region}. {line}"
    await log_world_event(
        occurrence.event_id,
        {
            "type": "economic",
            "name": data["name"],
            "region": occurrence.region_id,
            "phase": phase,
            "description": description,
        },
        conn=conn,
        at=at,
    )


async def run_market_events(conn: asyncpg.Connection, since: datetime, until: datetime) -> None:
    release = await conn.fetchrow("""
        SELECT (SELECT data FROM public.world_clock WHERE id = 'world_clock') AS clock,
               (SELECT COALESCE(jsonb_object_agg(id, data), '{}') FROM public.events) AS events,
               (SELECT jsonb_object_agg(id, data->>'name') FROM public.regions) AS regions
    """)
    assert release is not None
    install_world_clock(json.loads(release["clock"]))
    days = range(aethos_day(since) + 1, aethos_day(until) + 1)
    if not days:
        return

    templates = ordered_templates(json.loads(release["events"]))
    region_names = json.loads(release["regions"])
    rows = await conn.fetch("""
        SELECT DISTINCT ON (event_id, region_id) event_id, region_id, start_day, active_days, recovery_days, data
        FROM public.market_events ORDER BY event_id, region_id, start_day DESC
    """)
    latest = {}
    for row in rows:
        event_id, region_id = row["event_id"], row["region_id"]
        latest[event_id, region_id] = Occurrence(
            event_id, region_id, row["start_day"], row["active_days"], row["recovery_days"], json.loads(row["data"])
        )
    seen = {event_id for event_id, _ in latest}
    for day in days:
        at = aethos_dawn(day)
        for occurrence, phase in evaluate_dawn(day, season(at), templates, region_names, latest, seen):
            if phase == "active":
                await conn.execute(
                    "INSERT INTO public.market_events (event_id, region_id, start_day, active_days, recovery_days, data)"
                    " VALUES ($1, $2, $3, $4, $5, $6::jsonb)",
                    occurrence.event_id,
                    occurrence.region_id,
                    occurrence.start_day,
                    occurrence.active_days,
                    occurrence.recovery_days,
                    json.dumps(occurrence.data),
                )
            await _log(conn, occurrence, phase, at)
