"""Hard backstop for a hang that swallows pytest-timeout's one-shot SIGALRM.

When the alarm lands inside an asyncio callback or a background task step,
asyncio logs and drops the Failed it raises, and pytest-timeout never re-arms,
so a hang that keeps the loop busy stays unbounded. faulthandler's watchdog
thread runs outside the loop: at twice the bound it dumps every thread's stack
and exits the process. Under xdist only the worker dies; the controller reports
the test as crashed and the rest still run.
"""

import asyncio
import faulthandler
import os
import signal
import threading
from collections.abc import Generator
from contextlib import suppress
from io import StringIO
from types import FrameType

import pytest
from _task_dump import write_pending_tasks
from pytest_timeout import Settings

_stderr_fd: int | None = None


def pytest_configure() -> None:
    global _stderr_fd
    # The real stderr, duplicated before capture swallows fd 2, so the dump is seen.
    _stderr_fd = os.dup(2)


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_protocol(item: pytest.Item):
    bound = float(item.config.getini("timeout") or 0)
    if bound > 0 and _stderr_fd is not None:
        faulthandler.dump_traceback_later(2 * bound, exit=True, file=_stderr_fd)
    try:
        yield
    finally:
        faulthandler.cancel_dump_traceback_later()


@pytest.hookimpl(wrapper=True)
def pytest_timeout_set_timer(settings: Settings) -> Generator[None, object, object]:
    if settings.method != "signal" or threading.current_thread() is not threading.main_thread():
        return (yield)

    previous = signal.getsignal(signal.SIGALRM)
    result = yield
    handler = signal.getsignal(signal.SIGALRM)
    if callable(handler) and handler is not previous:

        def dump_then_timeout(signum: int, frame: FrameType | None) -> None:
            __tracebackhide__ = True
            try:
                _dump_pending_tasks()
            except BaseException:
                with suppress(BaseException):
                    _write_stderr("Pending asyncio task dump failed.\n")
            handler(signum, frame)

        signal.signal(signal.SIGALRM, dump_then_timeout)
    return result


def _dump_pending_tasks() -> None:
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return

    out = StringIO()
    write_pending_tasks(out, loop)
    _write_stderr(out.getvalue())


def _write_stderr(message: str) -> None:
    if _stderr_fd is not None:
        with open(_stderr_fd, "w", encoding="utf-8", errors="backslashreplace", closefd=False) as out:
            out.write(message)
