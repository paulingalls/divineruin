"""Broadcast the current scene when the Aethos period changes during play."""

import asyncio
import logging
from typing import TYPE_CHECKING

from livekit.rtc.participant import PublishDataError

import aethos_clock
import db_content_queries
import db_queries
import event_types as E
from alignment_heartbeat import TRANSIENT_IO_ERRORS
from event_bus import GameEvent
from game_events import publish_game_event
from tool_support import location_for_period

if TYPE_CHECKING:
    from session_data import SessionData

logger = logging.getLogger("divineruin.events")


class TimeOfDayEvents:
    def __init__(self, session: "SessionData") -> None:
        self._session = session
        self._last_period: str | None = aethos_clock.period(aethos_clock.now())

    async def maybe_publish(self, events: list[GameEvent]) -> None:
        period = aethos_clock.period(aethos_clock.now())
        for event in events:
            if event.event_type == E.LOCATION_CHANGED:
                scene_period = event.payload["time_of_day"]
            elif event.event_type == E.SESSION_INIT:
                scene_period = event.payload["world_state"]["time"]
            else:
                continue
            if scene_period != period:
                # An older scene can replace the room's period even after a successful send.
                self._last_period = None
        if period == self._last_period:
            return

        room = self._session.room
        if room is None:
            return
        try:
            players = await asyncio.gather(*(db_queries.get_player(pid) for pid in self._session.present_member_ids))
            locations = dict.fromkeys(
                [self._session.location_id, *(row["location_id"] for row in players if row and row.get("location_id"))]
            )
            for location_id in locations:
                location = await db_content_queries.get_location(location_id)
                if location is None:
                    raise RuntimeError(f"Cannot publish time of day for unknown location {location_id!r}")
                scene = location_for_period(location, period)
                if not room.isconnected():
                    return
                await publish_game_event(
                    room,
                    E.TIME_OF_DAY_CHANGED,
                    {
                        "location_id": location_id,
                        "time_of_day": period,
                        "atmosphere": scene.get("atmosphere", ""),
                        "ambient_sounds": scene["ambient_sounds"],
                    },
                )
        except (*TRANSIENT_IO_ERRORS, PublishDataError):
            logger.warning("Could not publish the current Aethos period", exc_info=True)
            return
        self._last_period = period
