"""Damage and target effects supplied by the loaded encounter pack."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable, Iterator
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
class Containment:
    links: Callable[[dict], dict]
    validate_links: Callable[[CombatState, dict], None]
    blocker: Callable[[dict, str | None, str | None], str | None]
    unlink: Callable[[CombatState, str], bool]
    facts: Callable[[CombatState, dict], tuple[list[dict], list[str]]]
    source: Callable[[CombatState, str], str | None]
    escape_dc: int


class VerdictRefusal(Protocol):
    def __call__(self, state: CombatState, target_id: str, *, hidden: set[str], protected: set[str]) -> str | None: ...


class WrathExclusions(Protocol):
    def __call__(
        self, state: CombatState, candidates: list[CombatParticipant], *, hidden: set[str], protected: set[str]
    ) -> tuple[set[str], list[str]]: ...


@dataclass(frozen=True)
class EncounterEffects:
    ac_bonus: Callable[[CombatState, str], int] | None = None
    save_modifier: Callable[[CombatState, str], int] | None = None
    verdict_refusal: VerdictRefusal | None = None
    wrath_exclusions: WrathExclusions | None = None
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
    containment: Containment | None = None
    target_alias: Callable[[CombatState, str], str] | None = None


def targets_with_aliases(state: CombatState, target_ids: Iterable[str]) -> set[str]:
    targets = set(target_ids)
    aliases = {
        alias(state, target_id)
        for effects in effect_registrations()
        if (alias := effects.target_alias) is not None
        for target_id in targets
    }
    return targets | aliases


def _containments() -> Iterator[Containment]:
    return (effects.containment for effects in effect_registrations() if effects.containment is not None)


def containment_links(spatial: dict) -> dict:
    return {key: link for containment in _containments() for key, link in containment.links(spatial).items()}


def validate_containment(state: CombatState, spatial: dict) -> None:
    for containment in _containments():
        containment.validate_links(state, containment.links(spatial))


def containment_blocker(spatial: dict, origin_id: str | None, target_id: str | None) -> str | None:
    for containment in _containments():
        if (blocker := containment.blocker(spatial, origin_id, target_id)) is not None:
            return blocker
    return None


def unlink_containment(state: CombatState, structure_id: str) -> bool:
    return any(containment.unlink(state, structure_id) for containment in _containments())


def containment_facts(state: CombatState, spatial: dict) -> tuple[list[dict], list[str]]:
    details, spoken = [], []
    for containment in _containments():
        role_details, role_spoken = containment.facts(state, spatial)
        details.extend(role_details)
        spoken.extend(role_spoken)
    return details, spoken


def containment_source(state: CombatState, target_id: str) -> str | None:
    for containment in _containments():
        if (source := containment.source(state, target_id)) is not None:
            return source
    return None


def containment_escape(state: CombatState, target_id: str) -> tuple[str, int] | None:
    for containment in _containments():
        if (source := containment.source(state, target_id)) is not None:
            return source, containment.escape_dc
    return None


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


def ac_bonus(state: CombatState | None, participant_id: str) -> int:
    if state is None:
        return 0
    return sum(
        effects.ac_bonus(state, participant_id) for effects in effect_registrations() if effects.ac_bonus is not None
    )


def save_modifier(state: CombatState | None, participant_id: str) -> int:
    if state is None:
        return 0
    return sum(
        effects.save_modifier(state, participant_id)
        for effects in effect_registrations()
        if effects.save_modifier is not None
    )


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


def verdict_refusal(state: CombatState, target_id: str) -> str | None:
    hidden, protected = hidden_ids(state), protected_ids(state)
    for effects in effect_registrations():
        if effects.verdict_refusal is not None:
            reason = effects.verdict_refusal(state, target_id, hidden=hidden, protected=protected)
            if reason is not None:
                return reason
    return None


def wrath_exclusions(state: CombatState, candidates: list[CombatParticipant]) -> tuple[set[str], list[str]]:
    hidden, protected = hidden_ids(state), protected_ids(state)
    excluded: set[str] = set()
    spared: list[str] = []
    for effects in effect_registrations():
        if effects.wrath_exclusions is not None:
            ids, cues = effects.wrath_exclusions(state, candidates, hidden=hidden, protected=protected)
            excluded.update(ids)
            spared.extend(cues)
    return excluded, spared


def turn_refusal(state: CombatState, target: CombatParticipant) -> str | None:
    for effects in effect_registrations():
        if effects.turn_refusal is not None:
            reason = effects.turn_refusal(state, target)
            if reason is not None:
                return reason
    return None
