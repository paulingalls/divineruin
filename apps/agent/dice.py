"""Dice notation parser and roller.

Supports: d20, 2d6, 4d6kh3 (keep highest), 4d6kl1 (keep lowest),
1d8+3, 2d6-1. Accepts seeded RNG for deterministic testing.
"""

import random
import re
from collections import deque
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass

_DICE_RE = re.compile(
    r"^(\d*)d(\d+)"
    r"(?:k([hl])(\d+))?"
    r"([+-]\d+)?$",
    re.IGNORECASE,
)

_roll_source: ContextVar[Callable[[int, int], int] | None] = ContextVar("roll_source", default=None)


@dataclass(frozen=True)
class DiceResult:
    notation: str
    rolls: list[int]
    dropped: list[int]
    total: int


@contextmanager
def scripted_rolls(faces: Mapping[int, int | Sequence[int]]) -> Iterator[None]:
    """Supply constant faces or finite queues by die size within this scope."""
    constants: dict[int, int] = {}
    queues: dict[int, deque[int]] = {}
    for sides, script in faces.items():
        if type(sides) is not int or sides < 1:
            raise ValueError(f"Invalid scripted die size: {sides!r}")
        if isinstance(script, int):
            values = (script,)
        elif isinstance(script, Sequence) and not isinstance(script, (str, bytes, bytearray)):
            values = tuple(script)
        else:
            raise ValueError(f"Expected an integer face or a sequence for d{sides}: {script!r}")
        for face in values:
            if type(face) is not int or not 1 <= face <= sides:
                raise ValueError(f"Invalid scripted face for d{sides}: {face!r}")
        if isinstance(script, int):
            constants[sides] = script
        else:
            queues[sides] = deque(values)

    first_draw_error: RuntimeError | None = None

    def remaining(*, include_empty: bool = False) -> str:
        return ", ".join(f"d{sides}={list(queue)}" for sides, queue in queues.items() if queue or include_empty)

    def draw(_low: int, sides: int) -> int:
        nonlocal first_draw_error
        if sides in constants:
            return constants[sides]
        queue = queues.get(sides)
        if queue:
            return queue.popleft()
        reason = "No scripted faces" if queue is None else "Scripted faces exhausted"
        error = RuntimeError(f"{reason} for d{sides}. Remaining: {remaining(include_empty=True) or 'none'}")
        if first_draw_error is None:
            first_draw_error = error
        raise error

    token = _roll_source.set(draw)
    try:
        yield
    except BaseException as error:
        if first_draw_error is not None and first_draw_error is not error:
            error.add_note(str(first_draw_error))
        if leftovers := remaining():
            error.add_note(f"Unconsumed scripted rolls: {leftovers}")
        raise
    else:
        leftovers = remaining()
        if first_draw_error is not None:
            if leftovers:
                first_draw_error.add_note(f"Unconsumed scripted rolls: {leftovers}")
            raise first_draw_error
        if leftovers:
            raise RuntimeError(f"Unconsumed scripted rolls: {leftovers}")
    finally:
        _roll_source.reset(token)


def roll(notation: str, rng: random.Random | None = None) -> DiceResult:
    """Roll dice from a notation string. Raises ValueError for invalid input."""
    clean = notation.strip().lower()
    m = _DICE_RE.match(clean)
    if not m:
        raise ValueError(f"Invalid dice notation: '{notation}'")

    count = int(m.group(1)) if m.group(1) else 1
    sides = int(m.group(2))

    if count < 1 or sides < 1:
        raise ValueError(f"Invalid dice notation: '{notation}'")

    keep_mode = m.group(3)  # 'h' or 'l' or None
    keep_count = int(m.group(4)) if m.group(4) else None
    bonus = int(m.group(5)) if m.group(5) else 0

    if keep_count is not None and keep_count > count:
        raise ValueError(f"Cannot keep {keep_count} dice when only rolling {count}")

    if rng is not None:
        draw = rng.randint
    else:
        draw = _roll_source.get()
        if draw is None:
            draw = random.SystemRandom().randint
    all_rolls = [draw(1, sides) for _ in range(count)]

    if keep_count is not None:
        sorted_rolls = sorted(all_rolls, reverse=(keep_mode == "h"))
        kept = sorted_rolls[:keep_count]
        dropped = sorted_rolls[keep_count:]
    else:
        kept = list(all_rolls)
        dropped = []

    total = sum(kept) + bonus

    return DiceResult(
        notation=clean,
        rolls=kept,
        dropped=dropped,
        total=total,
    )


def _ordinary_dice(notation: str) -> tuple[int, int, int]:
    if notation.strip() == "0":
        return 0, 0, 0
    match = _DICE_RE.fullmatch(notation.strip())
    if not match or match.group(3):
        raise ValueError(f"Invalid ordinary dice notation: '{notation}'")
    count, sides = int(match.group(1) or 1), int(match.group(2))
    if count < 1 or sides < 1:
        raise ValueError(f"Invalid ordinary dice notation: '{notation}'")
    return count, sides, int(match.group(5) or 0)


def maximum(notation: str) -> int:
    """Maximum of ordinary dice notation; keep modes have no spell damage contract."""
    count, sides, bonus = _ordinary_dice(notation)
    return count * sides + bonus


def average(notation: str) -> float:
    """Expected total of ordinary dice before any combat modifiers."""
    count, sides, bonus = _ordinary_dice(notation)
    return count * (sides + 1) / 2 + bonus
