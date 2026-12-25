"""Speech types and constants shared by background process modules."""

from __future__ import annotations

import asyncio
import enum
from dataclasses import dataclass, field
from time import time

COMPANION_IDLE_SECS = 45.0


class SpeechPriority(enum.IntEnum):
    ROUTINE = 0
    IMPORTANT = 1
    CRITICAL = 2


@dataclass(eq=False)
class GuidanceCue:
    level: int
    revoked: asyncio.Event = field(default_factory=asyncio.Event)


@dataclass(order=True)
class PendingSpeech:
    priority: SpeechPriority
    instructions: str = field(compare=False)
    created: float = field(default_factory=time, compare=False)
    stinger_sound: str | None = field(default=None, compare=False)
    recipient_id: str | None = field(default=None, compare=False)
    is_displeasure: bool = field(default=False, compare=False)
    # May this be spoken while a fight is running? Default NO: the background process is
    # session-scoped since story-023, so it now runs THROUGH combat, and proactive speech
    # delivered there breaks the DM off mid-beat. Only a producer whose whole point is to reach
    # the player during a fight opts in (the Fennick advance warning).
    combat_safe: bool = field(default=False, compare=False)
    silence_generated: bool = field(default=False, compare=False)
    guidance: GuidanceCue | None = field(default=None, compare=False)
    retain: bool = field(default=False, compare=False)
