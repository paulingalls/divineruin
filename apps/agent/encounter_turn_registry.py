"""Dispatch scheduling hooks in encounter lifecycle order."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol

from encounter_registry import turn_registrations

if TYPE_CHECKING:
    from combat_fate_rolls import PacketRolls
    from combat_participant import CombatParticipant
    from combat_state import CombatState
    from session_data import SessionData


class TurnStart(Protocol):
    def __call__(
        self,
        session: SessionData,
        state: CombatState,
        actor: CombatParticipant | None,
        *,
        conn: Any,
        queries: Any,
        concentration_break_mod: Any,
        sink: Any,
        progress: PacketRolls | None,
        held: bool,
    ) -> Awaitable[bool]: ...


@dataclass(frozen=True)
class EncounterTurns:
    turn_start: TurnStart | None = None
    forced_movement: Callable[[CombatState, CombatParticipant | None], dict | None] | None = None
    expire_before_wrap: Callable[[CombatState], None] | None = None
    advance_round: Callable[[CombatState], None] | None = None
    resolution_order: Callable[[CombatState, list[str]], list[str]] | None = None
    after_move: Callable[[CombatState], None] | None = None
    round_wrap: Callable[[CombatState], None] | None = None


async def turn_start(
    session: SessionData,
    state: CombatState,
    actor: CombatParticipant | None,
    *,
    conn: Any,
    queries: Any,
    concentration_break_mod: Any,
    sink: Any,
    progress: PacketRolls | None,
    held: bool = False,
) -> bool:
    for turns in turn_registrations():
        if turns.turn_start is not None and await turns.turn_start(
            session,
            state,
            actor,
            conn=conn,
            queries=queries,
            concentration_break_mod=concentration_break_mod,
            sink=sink,
            progress=progress,
            held=held,
        ):
            return True
    return False


def forced_movement(state: CombatState, actor: CombatParticipant | None) -> dict | None:
    for turns in turn_registrations():
        if turns.forced_movement is not None:
            movement = turns.forced_movement(state, actor)
            if movement is not None:
                return movement
    return None


def expire_before_wrap(state: CombatState) -> None:
    for turns in turn_registrations():
        if turns.expire_before_wrap is not None:
            turns.expire_before_wrap(state)


def advance_round(state: CombatState) -> None:
    for turns in turn_registrations():
        if turns.advance_round is not None:
            turns.advance_round(state)


def resolution_order(state: CombatState, ordered_ids: list[str]) -> list[str]:
    for turns in turn_registrations():
        if turns.resolution_order is not None:
            ordered_ids = turns.resolution_order(state, ordered_ids)
    return ordered_ids


def after_move(state: CombatState) -> None:
    for turns in turn_registrations():
        if turns.after_move is not None:
            turns.after_move(state)


def round_wrap(state: CombatState) -> None:
    for turns in turn_registrations():
        if turns.round_wrap is not None:
            turns.round_wrap(state)
