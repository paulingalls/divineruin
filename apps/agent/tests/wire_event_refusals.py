"""Exercise combat event admission and capture room packets for mobile replay."""

import asyncio
import json
import sys

from _paid_tests import install_paid_call_guard


async def refusal(packet: dict, *, buffered: bool = False) -> dict:
    from sample_fixtures import make_mock_room

    from combat_events import EventSink
    from event_bus import EventBus
    from game_events import publish_game_event

    room = make_mock_room()
    bus = EventBus()
    event_type, payload = packet["type"], {key: value for key, value in packet.items() if key != "type"}
    error = None
    pending = None
    try:
        if buffered:
            sink = EventSink()
            await sink.emit(room, event_type, payload, event_bus=bus)
            pending = len(sink.captured)
        else:
            recipient = [payload["player_id"]] if event_type == "patron_abilities_updated" else None
            if event_type == "session_init":
                recipient = [payload["character"]["player_id"]]
            await publish_game_event(room, event_type, payload, bus, destination_identities=recipient)
    except ValueError as exc:
        error = str(exc)
        if buffered:
            pending = len(sink.captured)
    return {
        "error": error,
        "bus": len(bus.drain()),
        "room": room.local_participant.publish_data.call_count,
        "pending": pending,
    }


async def main() -> None:
    install_paid_call_guard()
    if "--fight" in sys.argv:
        from wire_combat_fight import capture_fight

        print(json.dumps(await capture_fight()))
        return
    packets = json.load(sys.stdin)
    results = [await refusal(packet) for packet in packets]
    print(json.dumps({"direct": results, "buffered": await refusal(packets[0], buffered=True)}))


if __name__ == "__main__":
    asyncio.run(main())
