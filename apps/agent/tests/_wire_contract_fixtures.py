from unittest.mock import AsyncMock


def _captured_wire(pub: AsyncMock) -> dict:
    """Reconstruct the top-level wire object from a captured publish_game_event call.

    publish_game_event(room, event_type, payload, event_bus) flat-merges
    {"type": event_type, **payload} onto the data channel (game_events.py).
    """
    assert pub.await_args is not None, "publish_game_event was never awaited"
    _room, event_type, payload, *_ = pub.await_args.args
    return {"type": event_type, **payload}
