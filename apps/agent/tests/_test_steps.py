"""Monotonic diagnostics for integration-test waits."""

import asyncio
from collections.abc import Awaitable, Iterator
from contextlib import contextmanager
from subprocess import TimeoutExpired
from time import monotonic
from typing import TypeVar

HANG_LIMIT = 25
T = TypeVar("T")


class StepTimeout(TimeoutError):
    pass


class TestSteps:
    __test__ = False

    def __init__(self) -> None:
        self.completed: list[str] = []
        self.active: dict[str, float] = {}

    @contextmanager
    def step(self, label: str) -> Iterator[None]:
        start = self.active[label] = monotonic()
        try:
            yield
        except StepTimeout:
            raise
        except (TimeoutError, TimeoutExpired) as error:
            now = monotonic()
            earlier = ", ".join(self.completed) or "none"
            pending = (
                ", ".join(f"{name} ({now - began:.3f}s)" for name, began in self.active.items() if name != label)
                or "none"
            )
            raise StepTimeout(
                f"{label} timed out after {now - start:.3f}s. Completed steps: {earlier}. Pending steps: {pending}"
            ) from error
        else:
            self.completed.append(f"{label} ({monotonic() - start:.3f}s)")
        finally:
            del self.active[label]

    async def wait(self, label: str, operation: Awaitable[T]) -> T:
        with self.step(label):
            async with asyncio.timeout(HANG_LIMIT):
                return await operation
