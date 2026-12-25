"""Release and observe regional drift through the shared world harness."""

from datetime import datetime
from decimal import Decimal
from pathlib import Path

from acceptance._world_loop_harness import Child, Harness, completed
from acceptance.content_plan_state import read_catalog, write_catalog
from acceptance.market_loop_fixtures import publish

JOB = "corruption"
EVENT = "regional_corruption"
ISLE_RISE = "Spindle Isle's bells ring under water."
ISLE_LATER = "Spindle Isle's bells fall silent."
CRAGS_RISE = "A hum rolls out of the Crags."


def drift(start: int, rate: float, *thresholds: tuple[int | float, str, str]) -> dict:
    return {
        "start": start,
        "base_drift": rate,
        "thresholds": [{"level": level, "rise": rise, "fall": fall} for level, rise, fall in thresholds],
    }


async def release(loop: Harness, content: Path, **settings: dict | None) -> None:
    regions = read_catalog(content, "regions")
    for row in regions:
        if row["id"] not in settings:
            continue
        if (value := settings[row["id"]]) is None:
            row.pop("corruption", None)
        else:
            row["corruption"] = value
    write_catalog(content, "regions", regions)
    await publish(loop, content)


async def levels(loop: Harness) -> dict[str, Decimal | None]:
    rows = await loop.db.fetch("SELECT region_id, (data->>'corruption')::numeric AS level FROM public.region_state")
    return {row["region_id"]: row["level"] for row in rows}


def crossing(at: datetime, region: str, line: str) -> tuple:
    return EVENT, at, {"type": "corruption", "region": region, "description": line}


async def turn(child: Child, until: datetime, *, ticks: int = 1) -> None:
    await child.turn(until)
    await completed(child, JOB, until, ticks=ticks)
