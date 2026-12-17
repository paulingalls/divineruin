import json
from unittest.mock import AsyncMock

import pytest
from test_game_events import room

import event_types as E
import hp_changed_payload
from combat_events import EventSink
from event_bus import EventBus
from game_events import publish_game_event

SCHEMA = "wire/hp_changed.schema.json"


@pytest.mark.parametrize(
    ("field", "value", "diagnostic"),
    [
        ("max", None, "required property is missing"),
        ("current", None, "required property is missing"),
        ("temp_hp", None, "required property is missing"),
        ("current", 0.5, "0.5 is not of type 'integer'"),
        ("max", 0.5, "0.5 is not of type 'integer'"),
        ("temp_hp", 0.5, "0.5 is not of type 'integer'"),
        ("current", -1, "-1 is less than the minimum of 0"),
        ("temp_hp", -1, "-1 is less than the minimum of 0"),
    ],
)
async def test_invalid_hp_is_refused_before_delivery(field: str, value: float | None, diagnostic: str) -> None:
    payload: dict[str, float] = {"current": 5, "max": 20, "temp_hp": 3}
    if value is None:
        del payload[field]
    else:
        payload[field] = value
    send = AsyncMock()
    bus = EventBus()

    with pytest.raises(ValueError) as error:
        await publish_game_event(room(send=send), E.HP_CHANGED, payload, bus)

    assert str(error.value) == f"{SCHEMA}: /{field}: {diagnostic}"
    assert bus.drain() == []
    send.assert_not_awaited()


async def test_combat_sink_refuses_invalid_hp_on_flush_and_clears_it() -> None:
    sink = EventSink()
    send = AsyncMock()
    bus = EventBus()
    await sink.emit(room(send=send), E.HP_CHANGED, {"current": 5, "temp_hp": 3}, event_bus=bus)

    with pytest.raises(ValueError) as error:
        await sink.flush()

    assert str(error.value) == f"{SCHEMA}: /max: required property is missing"
    await sink.flush()
    assert bus.drain() == []
    send.assert_not_awaited()


async def test_fallen_hp_and_empty_temporary_pool_reach_both_destinations() -> None:
    payload = hp_changed_payload.from_player({"hp": {"current": 0, "max": 20}})
    send = AsyncMock()
    bus = EventBus()

    await publish_game_event(room(send=send), E.HP_CHANGED, payload, bus)

    (event,) = bus.drain()
    assert event.event_type == E.HP_CHANGED
    assert event.payload == {"current": 0, "max": 20, "temp_hp": 0}
    send.assert_awaited_once()
    assert send.await_args is not None
    assert json.loads(send.await_args.args[0]) == {"type": E.HP_CHANGED, **event.payload}
