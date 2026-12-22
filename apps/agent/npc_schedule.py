"""Parse NPC schedules and resolve locations on the Aethos dial."""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from itertools import combinations

from aethos_clock import minute_of_day

_MINUTES_PER_DAY = 24 * 60
_SLOT = re.compile(r"([0-9]{2}):([0-9]{2})-([0-9]{2}):([0-9]{2})")


@dataclass(frozen=True)
class ScheduleSlot:
    key: str
    start: int
    end: int
    intervals: tuple[tuple[int, int], ...]


ParsedSchedule = tuple[tuple[ScheduleSlot, str], ...]


def parse_schedule_slot(slot: str) -> ScheduleSlot:
    match = _SLOT.fullmatch(slot)
    if match is None:
        raise ValueError(f"{slot!r}: expected HH:MM-HH:MM")
    start_hour, start_minute, end_hour, end_minute = map(int, match.groups())
    if start_hour >= 24:
        raise ValueError(f"{slot!r}: invalid start hour")
    if start_minute >= 60:
        raise ValueError(f"{slot!r}: invalid start minute")
    if end_minute >= 60:
        raise ValueError(f"{slot!r}: invalid end minute")
    start = start_hour * 60 + start_minute
    end = end_hour * 60 + end_minute
    if end > _MINUTES_PER_DAY:
        raise ValueError(f"{slot!r}: 24:00 is the latest end")

    if start < end:
        intervals = ((start, end),)
    else:
        intervals = ((start, _MINUTES_PER_DAY),)
        if end:
            intervals += ((0, end),)
    return ScheduleSlot(slot, start, end, intervals)


def parse_schedule(schedule: Mapping[str, str]) -> ParsedSchedule:
    slots = tuple((parse_schedule_slot(key), location) for key, location in schedule.items())
    for (first, _), (second, _) in combinations(slots, 2):
        if any(
            max(start, other_start) < min(end, other_end)
            for start, end in first.intervals
            for other_start, other_end in second.intervals
        ):
            raise ValueError(f"{first.key!r} overlaps {second.key!r}: schedule slots must be disjoint")
    return slots


def location_for_schedule(schedule: Mapping[str, str], instant: datetime) -> str | None:
    slots = parse_schedule(schedule)
    minute = minute_of_day(instant)
    for slot, location in slots:
        if any(start <= minute < end for start, end in slot.intervals):
            return location
    return None
