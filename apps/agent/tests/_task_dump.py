"""Render suspended asyncio await chains for failure diagnostics."""

import asyncio
import gc
import inspect
import traceback
from collections.abc import Iterator
from io import StringIO
from types import FrameType


def await_chain(awaitable: object, *, follow_wrappers: bool = True) -> Iterator[FrameType | str]:
    # Task.get_stack() exposes only the outer frame of a suspended coroutine.
    while awaitable is not None:
        if inspect.iscoroutine(awaitable):
            frame, awaitable = awaitable.cr_frame, awaitable.cr_await
        elif inspect.isgenerator(awaitable):
            frame, awaitable = awaitable.gi_frame, awaitable.gi_yieldfrom
        elif follow_wrappers and inspect.isasyncgen(awaitable):
            frame, awaitable = awaitable.ag_frame, awaitable.ag_await
        else:
            kind = type(awaitable).__name__
            if follow_wrappers and kind in {"async_generator_asend", "async_generator_athrow", "coroutine_wrapper"}:
                # CPython exposes the wrapped awaitable only through GC traversal.
                for referent in gc.get_referents(awaitable):
                    if inspect.iscoroutine(referent) or inspect.isasyncgen(referent):
                        awaitable = referent
                        break
                else:
                    yield kind
                    return
                continue
            yield kind
            return

        if frame is not None:
            yield frame


def write_pending_tasks(out: StringIO, loop: asyncio.AbstractEventLoop, *, follow_wrappers: bool = True) -> None:
    print("\nPending asyncio tasks", file=out)
    for task in sorted(asyncio.all_tasks(loop), key=lambda task: task.get_name()):
        coro = task.get_coro()
        print(f"{task.get_name()} {coro!r}", file=out)
        for entry in await_chain(coro, follow_wrappers=follow_wrappers):
            if isinstance(entry, FrameType):
                traceback.print_stack(entry, limit=1, file=out)
