"""Damage and target effects supplied by the loaded encounter pack."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol

from encounter_registry import effect_registrations

if TYPE_CHECKING:
    from check_resolution_attack import AttackResult
    from combat_damage_results import AutomaticDamageResult, SaveDamageResult
    from combat_participant import CombatParticipant
    from combat_state import CombatState
    from session_data import SessionData

    DamageResult = AttackResult | SaveDamageResult | AutomaticDamageResult


class AfterDamage(Protocol):
    def __call__(
        self,
        session: SessionData,
        state: CombatState,
        target: CombatParticipant,
        *,
        conn: Any,
        queries: Any,
        was_fallen: bool,
    ) -> Awaitable[list[dict]]: ...


@dataclass(frozen=True)
class EncounterEffects:
    guard_target: Callable[[CombatState, str], None] | None = None
    guard_damage: Callable[[CombatState, CombatParticipant, CombatParticipant, DamageResult], DamageResult] | None = (
        None
    )
    record_attack: Callable[[CombatState, CombatParticipant, CombatParticipant, dict], None] | None = None
    preserves_charm: Callable[[CombatState, str], bool] | None = None
    extra_vulnerability: Callable[[CombatState, CombatParticipant, dict], bool] | None = None
    destroyed: Callable[[CombatState, CombatParticipant], None] | None = None
    participant_departing: Callable[[CombatState, str], None] | None = None
    after_damage: AfterDamage | None = None
    protected_ids: Callable[[CombatState], set[str]] | None = None
    hidden_ids: Callable[[CombatState], set[str]] | None = None
    turn_refusal: Callable[[CombatState, CombatParticipant], str | None] | None = None


def participant_departing(state: CombatState, player_id: str) -> None:
    for effects in effect_registrations():
        if effects.participant_departing is not None:
            effects.participant_departing(state, player_id)


def guard_target(state: CombatState | None, target_id: str) -> None:
    if state is None:
        return
    for effects in effect_registrations():
        if effects.guard_target is not None:
            effects.guard_target(state, target_id)


def guard_damage(
    state: CombatState | None, attacker: CombatParticipant, target: CombatParticipant, result: DamageResult
) -> DamageResult:
    if state is None:
        return result
    for effects in effect_registrations():
        if effects.guard_damage is not None:
            result = effects.guard_damage(state, attacker, target, result)
    return result


def record_attack(
    state: CombatState | None, attacker: CombatParticipant, target: CombatParticipant, action: dict
) -> None:
    if state is None:
        return
    for effects in effect_registrations():
        if effects.record_attack is not None:
            effects.record_attack(state, attacker, target, action)


def preserves_charm(state: CombatState | None, attacker_id: str) -> bool:
    return state is not None and any(
        effects.preserves_charm is not None and effects.preserves_charm(state, attacker_id)
        for effects in effect_registrations()
    )


def extra_vulnerability(state: CombatState | None, target: CombatParticipant, action: dict) -> bool:
    return state is not None and any(
        effects.extra_vulnerability is not None and effects.extra_vulnerability(state, target, action)
        for effects in effect_registrations()
    )


def destroyed(state: CombatState | None, target: CombatParticipant) -> None:
    if state is None:
        return
    for effects in effect_registrations():
        if effects.destroyed is not None:
            effects.destroyed(state, target)


async def after_damage(
    session: SessionData,
    state: CombatState | None,
    target: CombatParticipant,
    *,
    conn: Any,
    queries: Any,
    was_fallen: bool,
) -> list[dict]:
    renewals: list[dict] = []
    if state is None:
        return renewals
    for effects in effect_registrations():
        if effects.after_damage is not None:
            renewals.extend(
                await effects.after_damage(session, state, target, conn=conn, queries=queries, was_fallen=was_fallen)
            )
    return renewals


def protected_ids(state: CombatState) -> set[str]:
    ids: set[str] = set()
    for effects in effect_registrations():
        if effects.protected_ids is not None:
            ids.update(effects.protected_ids(state))
    return ids


def hidden_ids(state: CombatState) -> set[str]:
    ids: set[str] = set()
    for effects in effect_registrations():
        if effects.hidden_ids is not None:
            ids.update(effects.hidden_ids(state))
    return ids


def turn_refusal(state: CombatState, target: CombatParticipant) -> str | None:
    for effects in effect_registrations():
        if effects.turn_refusal is not None:
            reason = effects.turn_refusal(state, target)
            if reason is not None:
                return reason
    return None
