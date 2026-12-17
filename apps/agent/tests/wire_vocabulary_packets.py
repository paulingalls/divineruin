"""Capture serialized agent packets for the mobile wire vocabulary test."""

import asyncio
import json

from _paid_tests import install_paid_call_guard


async def main() -> None:
    install_paid_call_guard()

    from catalog_fixtures import install_session_catalogs
    from sample_fixtures import make_mock_room

    from caster_state import ResonanceTrack
    from condition_catalog import CONDITION_CATALOG
    from creation_tools import push_creation_music
    from hollow_echo import OVERREACH_THRESHOLD, HollowEchoResult, resolve_hollow_echo
    from hollow_echo_events import publish_hollow_echo
    from resonance import FLICKERING_MAX
    from resonance_events import publish_resonance_changed
    from session_data import SessionData
    from world_schema import schema_enum

    install_session_catalogs()
    room = make_mock_room()
    session = SessionData(player_id="wire-player", location_id="wire-location", room=room)

    tracks: dict[str, ResonanceTrack] = {}
    for current in range(FLICKERING_MAX + 2):
        track = ResonanceTrack(current=current)
        tracks.setdefault(track.state, track)
    for track in tracks.values():
        session.resonance = track
        await publish_resonance_changed(session)

    echoes: dict[str, HollowEchoResult] = {}
    for roll in range(1, 21):
        echo = resolve_hollow_echo(roll, OVERREACH_THRESHOLD)
        echoes.setdefault(echo.band, echo)
    for echo in echoes.values():
        await publish_hollow_echo(session, echo)

    for music_state in schema_enum("vocabulary.schema.json", "$defs", "music_state"):
        await push_creation_music(music_state, room, session.event_bus)

    packets = []
    for call in room.local_participant.publish_data.await_args_list:
        assert call.kwargs == {"reliable": True, "topic": "game_events"}
        packets.append(call.args[0].decode("utf-8"))
    print(json.dumps({"packets": packets, "conditionNames": sorted(CONDITION_CATALOG)}))


if __name__ == "__main__":
    asyncio.run(main())
