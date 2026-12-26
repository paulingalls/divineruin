"""Drive one serialized pulse through the real Still background tick."""

import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

from background_process import BackgroundProcess
from event_bus import GameEvent


def live_party(walk):
    generations = getattr(walk, "dwell_generations", dict.fromkeys(walk.players, 1))
    walk.sd.multiplayer_owner = SimpleNamespace(
        lifecycle=SimpleNamespace(is_live=generations.__contains__, current_generation=generations.get)
    )


@asynccontextmanager
async def background(walk):
    live_party(walk)
    process = BackgroundProcess(walk.session, walk.sd)
    assert walk.sd.background is None
    walk.sd.background = process
    process._rebuild_warm_layer = AsyncMock(return_value=True)
    process._alignment.maybe_tick = AsyncMock()
    done = asyncio.Event()
    pulse = "test-dwell-pulse"
    seen = False
    handle, deliver = process._handle_events, process._deliver_speech

    def handle_events(events):
        nonlocal seen
        seen = any(event.event_type == pulse for event in events)
        return handle(events)

    async def deliver_speech():
        await deliver()
        if seen:
            done.set()

    async def tick(limit: float | None = 5):
        run = process._task
        assert run is not None
        done.clear()
        walk.sd.event_bus.publish(GameEvent(pulse, {}))
        async with asyncio.timeout(limit):
            waiter = asyncio.create_task(done.wait())
            try:
                await asyncio.wait((waiter, run), return_when=asyncio.FIRST_COMPLETED)
                if run.done():
                    run.result()
            finally:
                waiter.cancel()

    process._handle_events = handle_events
    process._deliver_speech = deliver_speech
    process.start()
    try:
        await tick()
        yield tick
    finally:
        try:
            await process.stop()
        finally:
            walk.sd.background = None
