"""Aethos visit calendar and visit-scoped cart policy."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from random import Random
from typing import TYPE_CHECKING, TypedDict

from aethos_clock import AETHOS_EPOCH, DAY_START_HOUR, aethos_dawn, aethos_day
from catalog_parse import parse_dict, parse_int, parse_str

if TYPE_CHECKING:
    from inventory_pools import InventoryPool

EXOTIC_POOL = "exotic_goods"


class FeatureItem(TypedDict):
    item_id: str
    road_story: str


class Rumor(TypedDict):
    item_id: str
    quest_id: str
    stage_id: str
    hook: str


@dataclass(frozen=True)
class Itinerary:
    location_id: str
    arrivals: tuple[int, int]
    opens_minute: int
    closes_minute: int
    feature_rotation: tuple[FeatureItem, ...]
    rumors: tuple[Rumor, ...] = ()


@dataclass(frozen=True)
class Visit:
    id: str
    arrival_day: int
    last_day: int


@dataclass(frozen=True)
class Opening:
    visit_id: str
    ordinal: int
    today: int
    opens_at: datetime
    closes_at: datetime
    leaves_at: datetime


def now() -> datetime:
    return datetime.now(UTC)


def _parse_feature_rotation(raw: object, field: str) -> tuple[FeatureItem, ...]:
    if not isinstance(raw, list) or len(raw) < 2:
        raise ValueError(f"{field} must contain at least two entries")
    rotation: list[FeatureItem] = []
    seen: set[str] = set()
    for index, value in enumerate(raw):
        ctx = f"{field}[{index}]"
        entry = parse_dict(value, ctx)
        if entry.keys() != {"item_id", "road_story"}:
            raise ValueError(f"{ctx} must contain only item_id and road_story")
        item_id = parse_str(entry["item_id"], f"{ctx}.item_id")
        story = parse_str(entry["road_story"], f"{ctx}.road_story")
        if not item_id.strip():
            raise ValueError(f"{ctx}.item_id must be nonblank")
        if not story.strip() or story.splitlines() != [story]:
            raise ValueError(f"{ctx}.road_story must be a nonblank single line")
        if item_id in seen:
            raise ValueError(f"{field} repeats item {item_id!r}")
        seen.add(item_id)
        rotation.append(FeatureItem(item_id=item_id, road_story=story))
    return tuple(rotation)


def _parse_rumors(raw: object, field: str) -> tuple[Rumor, ...]:
    rumors: dict[str, Rumor] = {}
    if not isinstance(raw, list):
        raise ValueError(f"{field} must be a list")
    for index, value in enumerate(raw):
        ctx = f"{field}[{index}]"
        entry = parse_dict(value, ctx)
        keys = ("item_id", "quest_id", "stage_id", "hook")
        if entry.keys() != set(keys):
            raise ValueError(f"{ctx} must contain only item_id, quest_id, stage_id and hook")
        item_id, quest_id, stage_id, hook = (parse_str(entry[key], f"{ctx}.{key}") for key in keys)
        for key, text in zip(keys, (item_id, quest_id, stage_id, hook), strict=True):
            if not text.strip():
                raise ValueError(f"{ctx}.{key} must be nonblank")
        if hook.splitlines() != [hook]:
            raise ValueError(f"{ctx}.hook must be a single line")
        if item_id in rumors:
            raise ValueError(f"{field} repeats item {item_id!r}")
        rumors[item_id] = Rumor(item_id=item_id, quest_id=quest_id, stage_id=stage_id, hook=hook)
    return tuple(rumors.values())


def parse_itinerary(npc_id: str, npc: dict) -> Itinerary | None:
    if "itinerary" not in npc:
        return None
    field = f"npcs[{npc_id}].itinerary"
    raw = npc["itinerary"]
    if not isinstance(raw, dict) or raw.keys() - {"rumors"} != {"arrival_weekdays", "feature_rotation"}:
        raise ValueError(f"{field} requires arrival_weekdays and feature_rotation and allows optional rumors")
    days = raw["arrival_weekdays"]
    if not isinstance(days, list) or len(days) != 2 or any(type(day) is not int for day in days):
        raise ValueError(f"{field}.arrival_weekdays must be two integers")
    first, second = days
    if not (first >= 0 and second <= 5 and 3 <= second - first <= 4):
        raise ValueError(f"{field}.arrival_weekdays must fit two visits with an absent day between them")
    if npc.get("role_archetype") != "merchant_traveling" or npc.get("inventory_pool") != "general_supplies":
        raise ValueError(f"{field} requires the traveling role and general_supplies pool")
    schedule = npc.get("schedule")
    if not isinstance(schedule, dict) or len(schedule) != 1:
        raise ValueError(f"{field} requires one schedule slot")
    ((slot, location_id),) = schedule.items()
    match = re.fullmatch(r"([0-9]{2}):([0-5][0-9])-([0-9]{2}):([0-5][0-9])", slot)
    if not match or not isinstance(location_id, str) or not location_id:
        raise ValueError(f"{field} requires an HH:MM-HH:MM schedule and location")
    start_h, start_m, end_h, end_m = map(int, match.groups())
    start, end = start_h * 60 + start_m, end_h * 60 + end_m
    if not DAY_START_HOUR * 60 <= start < end <= 24 * 60:
        raise ValueError(f"{field} requires a daytime schedule from dawn through midnight")
    rotation = _parse_feature_rotation(raw["feature_rotation"], f"{field}.feature_rotation")
    rumors = _parse_rumors(raw.get("rumors", []), f"{field}.rumors")
    return Itinerary(location_id, (first, second), start, end, rotation, rumors)


def eligible_rumors(rumors: tuple[Rumor, ...], active_quests: list[dict]) -> tuple[Rumor, ...]:
    quests = {quest["quest_id"]: quest for quest in active_quests}
    eligible: list[Rumor] = []
    for rumor in rumors:
        quest_id = rumor["quest_id"]
        quest = quests.get(quest_id)
        if quest is None:
            continue
        stages = quest["stages"]
        field = f"player_quests[{quest_id}].current_stage"
        index = parse_int(quest["current_stage"], field)
        if not 0 <= index <= len(stages):
            raise ValueError(f"{field} is out of range: {index}")
        if index < len(stages) and stages[index]["id"] == rumor["stage_id"]:
            eligible.append(rumor)
    return tuple(eligible)


def visits_for_week(npc_id: str, itinerary: Itinerary, week: int) -> tuple[Visit, ...]:
    rng = Random(f"{npc_id}:itinerary:week:{week}")
    arrivals = (week * 7 + weekday for weekday in itinerary.arrivals)
    return tuple(Visit(f"{npc_id}:visit:{day}", day, day + rng.randrange(2)) for day in arrivals)


def _at_minute(day: int, minute: int) -> datetime:
    return aethos_dawn(day).astimezone(AETHOS_EPOCH.tzinfo) + timedelta(minutes=minute - DAY_START_HOUR * 60)


def opening(npc_id: str, itinerary: Itinerary, instant: datetime) -> Opening:
    today = aethos_day(instant)
    week = today // 7
    for visit in (*visits_for_week(npc_id, itinerary, week), *visits_for_week(npc_id, itinerary, week + 1)):
        for day in range(max(today, visit.arrival_day), visit.last_day + 1):
            closes = _at_minute(day, itinerary.closes_minute)
            if instant < closes:
                arrival_week, weekday = divmod(visit.arrival_day, 7)
                return Opening(
                    visit.id,
                    2 * arrival_week + itinerary.arrivals.index(weekday),
                    today,
                    _at_minute(day, itinerary.opens_minute),
                    closes,
                    _at_minute(visit.last_day, itinerary.closes_minute),
                )
    raise ValueError(f"No next opening for {npc_id}")


def is_present(itinerary: Itinerary, slot: Opening, location_id: str, instant: datetime) -> bool:
    return itinerary.location_id == location_id and slot.opens_at <= instant


def cart_pool(general: InventoryPool, exotics: InventoryPool, feature: FeatureItem) -> InventoryPool:
    return {
        **general,
        "tier_2_items": exotics["tier_2_items"] + general["tier_2_items"],
        "tier_3_items": [
            {
                "item_id": feature["item_id"],
                # The visit owns this stock. Fixed-merchant restocking cannot roll it.
                "settlements": [],
                "presence_chance": 0,
                "restock_check": "daily",
            }
        ],
    }
