"""Deterministic admission for a quest without primary progress."""

from typing import Literal

from content_retirement import is_retired
from exit_policy import GateFacts, exit_allowed

StartRefusal = Literal["retired", "giver", "timing"]


def start_refusal(
    quest: dict, *, giver_present: bool, facts: GateFacts, offered: bool = False, engine_start: bool = False
) -> StartRefusal | None:
    if is_retired(quest):
        return "retired"
    if engine_start:
        return None
    if not (giver_present or offered):
        return "giver"
    if not exit_allowed(quest.get("prerequisite"), facts):
        return "timing"
    return None
