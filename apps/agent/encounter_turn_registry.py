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
class TurnDamage:
    source_id: str
    action: str
    effect: dict
    progress_scope: str


@dataclass(frozen=True)
class EncounterTurns:
    turn_start: TurnStart | None = None
    turn_damage: Callable[[CombatState, CombatParticipant], TurnDamage | None] | None = None
    forced_movement: Callable[[CombatState, CombatParticipant | None], dict | None] | None = None
    expire_before_wrap: Callable[[CombatState], None] | None = None
    advance_round: Callable[[CombatState], None] | None = None
    resolution_order: Callable[[CombatState, list[str]], list[str]] | None = None
    movement_consumed: Callable[[CombatState, CombatParticipant], bool] | None = None
    speed_exempt: Callable[[CombatState, CombatParticipant], bool] | None = None
    after_move: Callable[[CombatState], None] | None = None
    in_pit: Callable[[CombatState, str], bool] | None = None
    climb_out: Callable[[CombatState, str], bool] | None = None
    movement_structures: Callable[[CombatState, dict, str], dict] | None = None
    defer_held_move_preflight: Callable[[CombatState], bool] | None = None
    position_changed: Callable[[CombatState, str, dict], None] | None = None
    move_end: Callable[[CombatState, str], None] | None = None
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


def turn_damage(state: CombatState, actor: CombatParticipant) -> TurnDamage | None:
    for turns in turn_registrations():
        if turns.turn_damage is not None and (damage := turns.turn_damage(state, actor)) is not None:
            return damage
    return None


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


def movement_consumed(state: CombatState, actor: CombatParticipant) -> bool:
    return any(hook.movement_consumed and hook.movement_consumed(state, actor) for hook in turn_registrations())


def speed_exempt(state: CombatState, actor: CombatParticipant) -> bool:
    return any(hook.speed_exempt and hook.speed_exempt(state, actor) for hook in turn_registrations())


def move_end(state: CombatState, actor_id: str) -> None:
    for turns in turn_registrations():
        if turns.move_end is not None:
            turns.move_end(state, actor_id)


def after_move(state: CombatState) -> None:
    for turns in turn_registrations():
        if turns.after_move is not None:
            turns.after_move(state)


def in_pit(state: CombatState, actor_id: str) -> bool:
    return any(turns.in_pit and turns.in_pit(state, actor_id) for turns in turn_registrations())


def climb_out(state: CombatState, actor_id: str) -> bool:
    return any(turns.climb_out and turns.climb_out(state, actor_id) for turns in turn_registrations())


def movement_structures(state: CombatState, spatial: dict, actor_id: str) -> dict:
    for turns in turn_registrations():
        if turns.movement_structures is not None:
            spatial = turns.movement_structures(state, spatial, actor_id)
    return spatial


def defer_held_move_preflight(state: CombatState) -> bool:
    return any(
        turns.defer_held_move_preflight and turns.defer_held_move_preflight(state) for turns in turn_registrations()
    )


def position_changed(state: CombatState, actor_id: str, destination: dict) -> None:
    for turns in turn_registrations():
        if turns.position_changed is not None:
            turns.position_changed(state, actor_id, destination)


def round_wrap(state: CombatState) -> None:
    for turns in turn_registrations():
        if turns.round_wrap is not None:
            turns.round_wrap(state)
