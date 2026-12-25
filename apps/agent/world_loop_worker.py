"""Process entry point for the world scheduler."""

import asyncio
import logging
import os
import signal
from collections.abc import Callable
from datetime import datetime, timedelta

import aethos_clock
import error_line
from production_preflight import production_preflight
from world_loop import Job, run_world_loop
from world_loop_corruption import CADENCE as CORRUPTION_CADENCE
from world_loop_corruption import run_corruption
from world_loop_gathering import run_gathering_respawn
from world_loop_market import run_market_events

JOBS = (
    Job("gathering_respawn", timedelta(minutes=10), run_gathering_respawn),
    Job("market_events", timedelta(minutes=10), run_market_events),
    Job("corruption", CORRUPTION_CADENCE, run_corruption),
)


async def main(
    jobs: tuple[Job, ...] = JOBS,
    clock: Callable[[], datetime] = aethos_clock.now,
) -> None:
    error_line.install("world")
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    signals = (signal.SIGTERM, signal.SIGINT)
    for sig in signals:
        loop.add_signal_handler(sig, stop.set)
    try:
        await production_preflight("world")
        await run_world_loop(os.environ["DATABASE_URL"], jobs, stop, clock)
    finally:
        for sig in signals:
            loop.remove_signal_handler(sig)


if __name__ == "__main__":
    asyncio.run(main())
