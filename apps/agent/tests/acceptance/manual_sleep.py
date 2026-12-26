"""Advance reconnect grace independently of wall time."""

import asyncio


class ManualSleep:
    def __init__(self) -> None:
        self.now = 0
        self.waiters: list[tuple[int, asyncio.Future[None]]] = []

    async def __call__(self, delay: float) -> None:
        future = asyncio.get_running_loop().create_future()
        self.waiters.append((self.now + int(delay), future))
        await future

    async def advance(self, seconds: int) -> None:
        self.now += seconds
        for deadline, future in tuple(self.waiters):
            if deadline <= self.now and not future.done():
                future.set_result(None)
        await asyncio.sleep(0)
        await asyncio.sleep(0)
