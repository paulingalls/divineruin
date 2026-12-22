"""Aethos visit calendar and visit-scoped cart policy."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from fractions import Fraction
from random import Random
from typing import TYPE_CHECKING, TypedDict

import aethos_clock
from aethos_clock import GameTime, aethos_day, aethos_instant, world_clock
from catalog_parse import parse_int
from npc_schedule import ParsedSchedule, parse_schedule
from world_schema import validate_world_row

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
    return aethos_clock.now()


def _validate_stock_uniqueness(item_ids: list[str], field: str) -> None:
    seen: set[str] = set()
    for item_id in item_ids:
        if item_id in seen:
            raise ValueError(f"{field} repeats item {item_id!r}")
        seen.add(item_id)


def parse_itinerary(npc_id: str, npc: dict) -> Itinerary | None:
    if "itinerary" not in npc:
        return None
    validate_world_row("npc", "npcs.json", npc_id, npc, definition="itinerantNpc")
    return itinerary_from_validated_npc(
        npc_id, npc, day_start_hour=world_clock().day_start_hour, schedule=parse_schedule(npc["schedule"])
    )


def itinerary_from_validated_npc(npc_id: str, npc: dict, *, day_start_hour: int, schedule: ParsedSchedule) -> Itinerary:
    field = f"npcs[{npc_id}].itinerary"
    raw = npc["itinerary"]
    first, second = raw["arrival_weekdays"]
    if not 3 <= second - first <= 4:
        raise ValueError(f"{field}.arrival_weekdays must fit two visits with an absent day between them")
    ((slot, location_id),) = schedule
    start, end = slot.start, slot.end
    if not day_start_hour * 60 <= start < end <= 24 * 60:
        raise ValueError(f"{field} requires a daytime schedule from dawn through midnight")
    rotation = tuple(raw["feature_rotation"])
    rumors = tuple(raw.get("rumors", ()))
    _validate_stock_uniqueness([entry["item_id"] for entry in rotation], f"{field}.feature_rotation")
    _validate_stock_uniqueness([entry["item_id"] for entry in rumors], f"{field}.rumors")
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
    clock = world_clock()
    offset = Fraction((minute - clock.day_start_hour * 60) * 60_000)
    return aethos_instant(GameTime(day, offset)).astimezone(clock.epoch.tzinfo)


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
