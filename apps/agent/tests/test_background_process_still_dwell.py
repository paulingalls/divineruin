import asyncio
from unittest.mock import AsyncMock, MagicMock

import asyncpg
from acceptance._encounter_registry_helpers import replace_family

from background_process import BackgroundProcess
from bg_speech import SpeechPriority
from encounter_state_registry import EncounterMaintenance
from event_bus import GameEvent
from session_data import SessionData
from session_limits import LimitClock


class ManualClock(LimitClock):
    def __init__(self) -> None:
        self.current = 100.0
        self.deadlines = asyncio.Queue[float]()
        self.advance = asyncio.Event()

    def now(self) -> float:
        return self.current

    async def wait(self, deadline: float, wake: asyncio.Event) -> None:
        self.deadlines.put_nowait(deadline)
        await self.advance.wait()
        self.advance.clear()
        self.current = deadline


def background(clock: ManualClock) -> tuple[BackgroundProcess, AsyncMock]:
    sd = SessionData(player_id="player-1", location_id="accord_guild_hall")
    process = BackgroundProcess(MagicMock(), sd, clock=clock)
    rebuild = AsyncMock(return_value=True)
    process._rebuild_warm_layer = rebuild
    process._alignment.maybe_tick = AsyncMock()
    process._deliver_speech = AsyncMock()
    return process, rebuild


async def test_transient_dwell_error_does_not_end_the_background_loop(monkeypatch, caplog) -> None:
    clock = ManualClock()
    process, rebuild = background(clock)
    fact = "Iona loses 4 strength."
    tick = AsyncMock(side_effect=[asyncpg.InterfaceError("connection lost"), fact])
    replace_family(monkeypatch, "architect", maintenance=EncounterMaintenance(tick, 10))

    process.start()
    try:
        async with asyncio.timeout(2):
            assert await clock.deadlines.get() == 110
            process._sd.event_bus.publish(GameEvent("test-pulse", {}))
            assert await clock.deadlines.get() == 110
        assert process._task is not None and not process._task.done()
        assert "Encounter maintenance failed" in caplog.text
        (cue,) = process._speech_queue
        assert cue.priority == SpeechPriority.CRITICAL
        assert fact in cue.instructions
        assert rebuild.await_count == 2
    finally:
        await process.stop()


async def test_maintenance_rebuilds_on_the_engine_cadence_without_family_ticks() -> None:
    clock = ManualClock()
    process, rebuild = background(clock)
    process.start()
    try:
        async with asyncio.timeout(2):
            assert await clock.deadlines.get() == 130
            clock.advance.set()
            assert await clock.deadlines.get() == 160
            clock.advance.set()
            assert await clock.deadlines.get() == 190
        assert rebuild.await_count == 3
        assert not process._speech_queue
    finally:
        await process.stop()
