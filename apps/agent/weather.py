"""Read and present the regional sky at an Aethos instant."""

import json
from datetime import datetime
from random import Random

import aethos_clock
from world_regions import require_region


def read_weather(region: dict, instant: datetime) -> dict[str, str] | None:
    """Replay this season's steps through the period containing the instant."""
    if "weather" not in region:
        return None

    authored = region["weather"]
    pattern = authored["seasons"][aethos_clock.season(instant)]
    kinds = authored["kinds"]
    weights = [pattern["weights"].get(kind["id"], 0) for kind in kinds]
    clock = aethos_clock.world_clock()
    day = aethos_clock.aethos_day(instant)
    first_day = day - (day - 1) % clock.season_length_days
    current_period = aethos_clock.period(instant)
    selected = None
    for step_day in range(first_day, day + 1):
        for period, _ in clock.period_starts:
            draw = Random(json.dumps([region["id"], step_day, period]))
            if selected is None or draw.random() >= pattern["hold"]:
                selected = draw.choices(kinds, weights=weights)[0]
            if step_day == day and period == current_period:
                return selected
    raise ValueError(f"Unknown Aethos period: {current_period}")


def location_weather(location: dict, instant: datetime) -> dict[str, str]:
    if location.get("open_sky"):
        kind = read_weather(require_region(location["region"]), instant)
        if kind is not None:
            return {"weather": kind["line"]}
    return {}


def weather_scene_segment(location: dict, instant: datetime) -> str:
    if line := location_weather(location, instant).get("weather"):
        return f"weather: {line}"
    return ""
