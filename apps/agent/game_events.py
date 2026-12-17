"""Data channel event publishing for client-side effects."""

from __future__ import annotations

import asyncio
import json
import logging
from typing import TYPE_CHECKING

from livekit import rtc

import event_types as E

if TYPE_CHECKING:
    from event_bus import EventBus

logger = logging.getLogger("divineruin.events")

MAX_CONNECT_WAIT_S = 10.0


async def _wait_for_connection(room: rtc.Room) -> None:
    """Wait until the room is connected, up to MAX_CONNECT_WAIT_S."""
    connected = asyncio.Event()

    def _on_connected() -> None:
        connected.set()

    room.on("connected", _on_connected)
    try:
        await asyncio.wait_for(connected.wait(), timeout=MAX_CONNECT_WAIT_S)
    except TimeoutError as err:
        raise RuntimeError(f"Room not connected after {MAX_CONNECT_WAIT_S:.1f}s") from err
    finally:
        room.off("connected", _on_connected)


async def publish_game_event(
    room: rtc.Room | None,
    event_type: str,
    payload: dict,
    event_bus: EventBus | None = None,
    *,
    destination_identities: list[str] | None = None,
) -> None:
    """Publish to the internal event bus first, so the background process sees
    the event whether or not client delivery succeeds; transport errors still raise.

    Skip the data channel if room is None. Wait up to MAX_CONNECT_WAIT_S for a
    disconnected room, then warn and skip the client send. Skip the event bus
    if event_bus is None.
    """
    if event_type == E.PATRON_ABILITIES_UPDATED:
        from patron_ability_wire import validate_snapshot

        validate_snapshot(payload)
        if destination_identities != [payload["player_id"]]:
            raise ValueError("Patron snapshot must target its player")
    if event_type == E.HP_CHANGED:
        from world_schema import schema_row_errors, schema_validator

        schema = "wire/hp_changed.schema.json"
        if errors := schema_row_errors(schema_validator(schema), payload):
            raise ValueError(f"{schema}: {'; '.join(errors)}")
    if event_type == E.SESSION_INIT:
        player_id = (payload.get("character") or {}).get("player_id")
        if player_id and destination_identities != [player_id]:
            raise ValueError("Session initialization must target its player")
    if event_type == E.DIVINE_FAVOR_CHANGED:
        from patron_ability_events import publish_patron_abilities

        await publish_patron_abilities(room, payload["player_id"], event_bus)

    if event_bus is not None:
        from event_bus import GameEvent

        event_bus.publish(GameEvent(event_type=event_type, payload=payload))
        logger.debug("Published %s event to event bus", event_type)

    if room is not None:
        if not room.isconnected():
            try:
                await _wait_for_connection(room)
            except RuntimeError:
                logger.warning("Room disconnected, skipping %s event", event_type)
                return
        data = json.dumps({"type": event_type, **payload}).encode("utf-8")
        if destination_identities is None:
            await room.local_participant.publish_data(data, reliable=True, topic="game_events")
        else:
            await room.local_participant.publish_data(
                data, reliable=True, topic="game_events", destination_identities=destination_identities
            )
        logger.debug("Published %s event to data channel", event_type)


async def publish_hidden_revealed(
    room: rtc.Room | None,
    *,
    element_id: str,
    attaches_to: str | None,
    description: str,
    skill: str,
    event_bus: EventBus | None = None,
) -> None:
    """Emit E.HIDDEN_REVEALED with the canonical reveal payload. Single source of truth for the
    4-key wire contract (element_id / attaches_to / description / skill) consumed by
    bg_event_handlers — both the gather rich-find and the discover check reveal paths route here so
    the payload shape can't drift between producers."""
    await publish_game_event(
        room,
        E.HIDDEN_REVEALED,
        {
            "element_id": element_id,
            "attaches_to": attaches_to,
            "description": description,
            "skill": skill,
        },
        event_bus=event_bus,
    )
