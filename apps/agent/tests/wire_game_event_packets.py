"""Exercise game event publication at the bus and room boundary."""

import asyncio
import json
from typing import cast
from unittest.mock import AsyncMock, patch

from _paid_tests import install_paid_call_guard
from event_wire_fixture import compose_wire_events
from sample_fixtures import make_mock_room

import event_types as E
from event_bus import EventBus
from game_events import publish_game_event, publish_hidden_revealed

EVENTS = compose_wire_events()
GUEST = EVENTS["session_end_guest"]


async def refusals() -> list[dict]:
    results = []
    for event_type, payload in [
        ("unregistered_event", {}),
        (E.PLAY_SOUND, {"type": E.PLAY_SOUND}),
        (E.PLAY_SOUND, {"type": E.DICE_ROLL}),
        (E.PLAY_SOUND, {"type": None}),
        (E.STATUS_EFFECT, cast(dict, [])),
        (E.INVENTORY_UPDATED, {"player_id": "wire-player", "inventory": []}),
        (E.SESSION_END, {key: value for key, value in GUEST.items() if key not in {"type", "summary"}}),
    ]:
        room = make_mock_room()
        bus = EventBus()
        error = None
        try:
            await publish_game_event(room, event_type, payload, bus)
        except ValueError as exc:
            error = str(exc)
        results.append(
            {"error": error, "bus": len(bus.drain()), "room": room.local_participant.publish_data.call_count}
        )
    return results


async def capture_events() -> tuple[list[str], str, dict[str, str]]:
    from caster_state import ResonanceTrack
    from hollow_echo import OVERREACH_THRESHOLD, resolve_hollow_echo
    from leveling import build_level_up_payload, get_level_up_rewards

    room = make_mock_room()
    bus = EventBus()
    fixtures = {}
    for packet in EVENTS.values():
        event_type = packet["type"]
        fixtures.setdefault(event_type, {key: value for key, value in packet.items() if key != "type"})

    representatives = {
        **fixtures,
        E.SET_MUSIC_STATE: {"music_state": "exploration"},
        E.LOCATION_CHANGED: {
            "previous_location": None,
            "new_location": "wire-location",
            "location_name": "Bell tower",
            "atmosphere": "",
            "region": "",
            "ambient_sounds": "",
            "time_of_day": "dusk",
            "connections": [],
            "tags": [],
            "map_locations": [],
        },
        E.COMBAT_STARTED: {
            "combat_id": "wire-combat",
            "encounter_id": "wire-encounter",
            "difficulty": "moderate",
            "initiative_order": [],
        },
        E.COMBAT_ENDED: {"combat_id": "wire-combat", "outcome": "victory", "xp_total": 0},
        E.SKILL_TIER_ADVANCED: {"skill": "perception", "old_tier": "untrained", "new_tier": "trained"},
        E.LEVEL_UP: {
            "player_id": "wire-player",
            **build_level_up_payload(1, get_level_up_rewards(1, 2)),
        },
        E.STATUS_EFFECT: {"action": "add", "effect_id": "blessed_1", "name": "Blessed", "category": "buff"},
        E.PLAYER_PORTRAIT_READY: {"url": "/api/assets/images/wire-portrait"},
        E.INVENTORY_UPDATED: {"player_id": "wire-player", "inventory_revision": "1", "inventory": []},
        E.ITEM_DURABILITY_HIT: {
            "item_id": "wire-sword",
            "item_type": "weapon",
            "current_hits": 1,
            "broken": False,
            "penalty": {},
        },
        E.QUEST_UPDATED: {
            "quest_id": "wire-quest",
            "quest_name": "Follow the bells",
            "new_stage": 1,
            "objective": "Find the bell tower",
        },
        E.RESONANCE_CHANGED: {"state": ResonanceTrack(current=0).state, "caster_id": "wire-player"},
        E.HOLLOW_ECHO_RESULT: {"band": resolve_hollow_echo(12, OVERREACH_THRESHOLD).band},
        E.HOLLOW_CORRUPTION_CHANGED: {
            "player_id": "wire-player",
            "level": 1,
            "previous": 0,
            "location_id": "wire-location",
        },
        E.WORLD_EVENT: {"event_id": "god_whisper:player_patron"},
        E.TRANSCRIPT_ENTRY: {
            "speaker": "dm",
            "character": None,
            "emotion": None,
            "player_id": None,
            "text": "The bells ring.",
            "timestamp": 1,
        },
        E.CREATION_CARDS: {"cards": []},
        E.CREATION_CARD_SELECTED: {"category": "name", "value": "Kael"},
    }
    with patch("db_queries.get_player_at_patron_revision", AsyncMock(return_value=({}, 0))):
        for event_type, payload in representatives.items():
            recipient = None
            if event_type == E.PATRON_ABILITIES_UPDATED:
                recipient = payload["player_id"]
            elif event_type == E.SESSION_INIT:
                recipient = payload["character"]["player_id"]
            await publish_game_event(
                room, event_type, payload, bus, destination_identities=[recipient] if recipient else None
            )
    packets = [call.args[0].decode() for call in room.local_participant.publish_data.await_args_list]
    cancelled = {key: value for key, value in EVENTS["session_end_cancelled"].items() if key != "type"}
    await publish_game_event(room, E.SESSION_END, cancelled, bus)
    cancellation = room.local_participant.publish_data.await_args.args[0].decode()
    session_packets = {}
    for name, packet in EVENTS.items():
        if packet["type"] == E.SESSION_INIT:
            payload = {key: value for key, value in packet.items() if key != "type"}
            await publish_game_event(
                room, E.SESSION_INIT, payload, bus, destination_identities=[payload["character"]["player_id"]]
            )
            session_packets[name] = room.local_participant.publish_data.await_args.args[0].decode()
    return packets, cancellation, session_packets


async def reveal() -> dict:
    from catalog_fixtures import install_session_catalogs

    from bg_event_handlers import handle_events
    from session_data import SessionData

    install_session_catalogs()
    room = make_mock_room()
    session = SessionData(player_id="wire-player", location_id="wire-location", room=room)
    await publish_hidden_revealed(
        room,
        element_id="wire-discovery",
        attaches_to=None,
        description="A bell rings.",
        skill="perception",
        event_bus=session.event_bus,
    )
    rebuild = handle_events(session.event_bus.drain(), session, [])
    return {
        "rebuild": rebuild,
        "reveals": session.recently_revealed_element_ids,
        "room": room.local_participant.publish_data.call_count,
    }


async def main() -> None:
    install_paid_call_guard()
    packets, cancellation, session_packets = await capture_events()
    print(
        json.dumps(
            {
                "refusals": await refusals(),
                "packets": packets,
                "cancellation": cancellation,
                "session_packets": session_packets,
                "reveal": await reveal(),
            }
        )
    )


if __name__ == "__main__":
    asyncio.run(main())
