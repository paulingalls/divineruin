"""Dispatch action hooks supplied by the installed encounter pack."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol, TypedDict, Unpack

from encounter_actions import action_kind
from encounter_registry import action_families, action_registrations

if TYPE_CHECKING:
    from check_resolution import SkillCheckResult
    from combat_fate_rolls import PacketRolls
    from combat_participant import CombatParticipant
    from combat_phase import ResolutionPacket
    from combat_state import CombatState
    from declarations import Declaration
    from session_data import SessionData
    from spells import Spell


class SpellInterception(TypedDict):
    target_id: str
    cue: str
    reason: str
    receipt: dict


class SpecialActionDeps(TypedDict):
    head: dict | None
    progress: PacketRolls | None
    conn: Any
    mutations: Any
    queries: Any
    concentration_break_mod: Any
    sink: Any
    reaction_save_advantage: bool
    psychic_shield_id: str | None


class SpecialAction(Protocol):
    def __call__(
        self,
        session: SessionData,
        state: CombatState,
        actor: CombatParticipant,
        action: dict,
        declaration: Declaration,
        /,
        **deps: Unpack[SpecialActionDeps],
    ) -> Awaitable[dict | None]: ...


class Search(Protocol):
    def __call__(
        self,
        session: SessionData,
        state: CombatState,
        actor: CombatParticipant,
        declaration: Declaration,
        *,
        queries: Any,
        conn: Any,
        progress: PacketRolls | None,
    ) -> Awaitable[dict]: ...


class DiscoveryDeps(TypedDict):
    synergy_context: str
    queries: Any
    mutations: Any
    conditions_mutations: Any
    db_mod: Any
    publish_roll: Callable[[SessionData, SkillCheckResult], Awaitable[None]]


class Investigate(Protocol):
    def __call__(
        self,
        session: SessionData,
        skill: str,
        target: str,
        /,
        *,
        synergy_context: str,
        queries: Any,
        mutations: Any,
        conditions_mutations: Any,
        db_mod: Any,
        publish_roll: Callable[[SessionData, SkillCheckResult], Awaitable[None]],
    ) -> Awaitable[str]: ...


@dataclass(frozen=True)
class DiscoveryInvestigation:
    prefix: str
    run: Investigate


@dataclass(frozen=True)
class EncounterDiscovery:
    reserved_targets: Callable[[CombatState | None], tuple[str, ...] | None]
    refusal: str
    investigation: DiscoveryInvestigation | None = None


class SpellRedirect(Protocol):
    def __call__(
        self,
        session: SessionData,
        state: CombatState,
        caster: CombatParticipant,
        declaration: Declaration,
        *,
        queries: Any,
        conn: Any,
        progress: PacketRolls | None,
        receipts: list[dict],
    ) -> Awaitable[Declaration | None]: ...


DeclarationCheck = Callable[["CombatState", str, "Declaration"], None]


class RangeCheck(Protocol):
    def __call__(
        self, state: CombatState, actor: CombatParticipant, action: dict, declaration: Declaration, *, declaring: bool
    ) -> str | None: ...


@dataclass(frozen=True)
class EncounterSearch:
    ids: tuple[str, ...]
    target: str
    resolve: Search


class ResolveTerrain(Protocol):
    def __call__(
        self,
        session: SessionData,
        state: CombatState,
        actor: CombatParticipant,
        operations: list[dict],
        receipts: list[dict],
        /,
        *,
        progress: PacketRolls | None,
        packet_deps: dict,
        legendary_kind: str | None,
    ) -> Awaitable[bool]: ...


@dataclass(frozen=True)
class EncounterTerrain:
    receipt_key: str
    legendary_kinds: tuple[str, ...]
    proposed_state: Callable[[CombatState, str, list[dict]], CombatState]
    prepare_legendary: Callable[[CombatState, CombatParticipant, dict, str, tuple[dict, ...]], dict]
    binds_legendary: Callable[[CombatState, CombatParticipant, str, object], bool]
    valid_held_declaration: Callable[[dict, Declaration], bool]
    resolve: ResolveTerrain


@dataclass(frozen=True)
class EncounterActions:
    priority: int
    early_declaration: DeclarationCheck | None = None
    declaration: DeclarationCheck | None = None
    stale: Callable[[CombatState, str, Declaration], str | None] | None = None
    voice: Callable[[CombatState, CombatParticipant, Declaration], None] | None = None
    pool_admission: Callable[[CombatState, CombatParticipant, Declaration], None] | None = None
    special_kinds: tuple[str, ...] = ()
    ability_kinds: tuple[str, ...] = ()
    targetless_kinds: tuple[str, ...] = ()
    recharge_eligible: Callable[[CombatState, dict], bool] | None = None
    special: SpecialAction | None = None
    search: EncounterSearch | None = None
    discovery: EncounterDiscovery | None = None
    range_check: RangeCheck | None = None
    structure_target: Callable[[CombatState, CombatParticipant, Declaration, CombatParticipant], bool] | None = None
    area: (
        Callable[[CombatState, CombatParticipant, dict, Declaration, dict | None], tuple[dict, list[str]] | None] | None
    ) = None
    weapon: (
        Callable[
            [SessionData, CombatState, ResolutionPacket, CombatParticipant, CombatParticipant, dict, dict | None, dict],
            Awaitable[dict | None],
        ]
        | None
    ) = None
    weapon_refusal: Callable[[CombatState, str, dict, str], str | None] | None = None
    condition_landing: Callable[[CombatState, CombatParticipant, CombatParticipant, dict, dict], bool] | None = None
    action_auto_hits: Callable[[dict], bool] | None = None
    automatic_hit: Callable[[CombatState, str, dict, str | None, dict | None], bool] | None = None
    weapon_target: (
        Callable[[CombatState, CombatParticipant, CombatParticipant, dict, dict], tuple[CombatParticipant, dict]] | None
    ) = None
    # True when the family's own receipt in the swing cursor already settled this swing's target,
    # so the core's later-swing line check must not refuse it.
    weapon_claimed: Callable[[dict], bool] | None = None
    spell_projection: (
        Callable[
            [CombatState, CombatParticipant, Declaration, Spell, list[dict] | None, dict],
            tuple[Declaration | None, list[dict] | None, SpellInterception | None],
        ]
        | None
    ) = None
    spell_redirect: SpellRedirect | None = None
    actions_hidden: Callable[[CombatParticipant], bool] | None = None
    automatic_reaction: Callable[[CombatParticipant], dict | None] | None = None
    unavailable: Callable[[CombatParticipant], str | None] | None = None
    direct_line_kinds: tuple[str, ...] = ()
    terrain: EncounterTerrain | None = None
    non_executable_kinds: tuple[str, ...] = ()
    kind_conditions: tuple[tuple[str, str], ...] = ()


def actions_hidden(actor: CombatParticipant) -> bool:
    return any(hook.actions_hidden and hook.actions_hidden(actor) for hook in action_registrations())


def automatic_reactions(actor: CombatParticipant) -> list[dict]:
    return [
        row
        for hook in action_registrations()
        if hook.automatic_reaction is not None and (row := hook.automatic_reaction(actor)) is not None
    ]


def recharge_eligible(state: CombatState, action: dict) -> bool:
    return all(
        actions.recharge_eligible is None or actions.recharge_eligible(state, action)
        for actions in action_registrations()
    )


def ability_kinds() -> tuple[str, ...]:
    return tuple(kind for actions in action_registrations() for kind in actions.ability_kinds)


def targetless_kinds() -> tuple[str, ...]:
    return tuple(kind for actions in action_registrations() for kind in actions.targetless_kinds)


def direct_line_kinds() -> tuple[str, ...]:
    return tuple(kind for actions in action_registrations() for kind in actions.direct_line_kinds)


def executable(action: dict) -> bool:
    kind = action_kind(action)
    return all(kind not in actions.non_executable_kinds for actions in action_registrations())


def applied_condition(action: dict | None) -> str | None:
    if action is None:
        return None
    kind = action_kind(action)
    for actions in action_registrations():
        for registered_kind, condition in actions.kind_conditions:
            if kind == registered_kind:
                return condition
    return action.get("applies_condition")


def unavailable_reason(actor: CombatParticipant) -> str | None:
    for actions in action_registrations():
        if actions.unavailable is not None and (reason := actions.unavailable(actor)) is not None:
            return reason
    return None


def guard_early_declaration(state: CombatState, actor_id: str, declaration: Declaration) -> None:
    for actions in action_registrations():
        if actions.early_declaration is not None:
            actions.early_declaration(state, actor_id, declaration)


def guard_declaration(state: CombatState, actor_id: str, declaration: Declaration) -> None:
    for actions in action_registrations():
        if actions.declaration is not None:
            actions.declaration(state, actor_id, declaration)


def packet_stale_reason(state: CombatState, actor_id: str, declaration: Declaration) -> str | None:
    guard_early_declaration(state, actor_id, declaration)
    for actions in action_registrations():
        if actions.stale is not None and (reason := actions.stale(state, actor_id, declaration)) is not None:
            return reason
        if actions.declaration is not None:
            actions.declaration(state, actor_id, declaration)
    return None


def guard_voice(state: CombatState, actor: CombatParticipant, declaration: Declaration) -> None:
    for actions in action_registrations():
        if actions.voice is not None:
            actions.voice(state, actor, declaration)


def validate_pool_action(state: CombatState, actor: CombatParticipant, action: dict, declaration: Declaration) -> bool:
    kind = action_kind(action)
    for actions in action_registrations():
        if actions.pool_admission is not None and kind in actions.special_kinds:
            actions.pool_admission(state, actor, declaration)
            return True
    return False


def allows_structure_target(
    state: CombatState, actor: CombatParticipant, declaration: Declaration, target: CombatParticipant
) -> bool:
    return any(
        actions.structure_target is not None and actions.structure_target(state, actor, declaration, target)
        for actions in action_registrations()
    )


def range_refusal(
    state: CombatState, actor: CombatParticipant, action: dict, declaration: Declaration, *, declaring: bool = False
) -> str | None:
    for actions in action_registrations():
        if actions.range_check is not None and (
            reason := actions.range_check(state, actor, action, declaration, declaring=declaring)
        ):
            return reason
    return None


def condition_landing(
    state: CombatState, owner: CombatParticipant, target: CombatParticipant, action: dict, summary: dict
) -> bool:
    return any(
        actions.condition_landing is not None and actions.condition_landing(state, owner, target, action, summary)
        for actions in action_registrations()
    )


def search_for(action: str | None) -> EncounterSearch | None:
    for actions in action_registrations():
        if actions.search is not None and action in actions.search.ids:
            return actions.search
    return None


async def resolve_special(
    session: SessionData,
    state: CombatState,
    actor: CombatParticipant,
    action: dict,
    declaration: Declaration,
    **deps: Unpack[SpecialActionDeps],
) -> dict | None:
    kind = action_kind(action)
    for actions in action_registrations():
        if actions.special is not None and kind in actions.special_kinds:
            result = await actions.special(session, state, actor, action, declaration, **deps)
            if result is not None:
                return result
    return None


def prepare_area(
    state: CombatState, actor: CombatParticipant, action: dict, declaration: Declaration, head: dict | None
) -> tuple[dict, list[str]] | None:
    for actions in action_registrations():
        if actions.area is not None and (prepared := actions.area(state, actor, action, declaration, head)) is not None:
            return prepared
    return None


async def resolve_weapon(
    session: SessionData,
    state: CombatState,
    packet: ResolutionPacket,
    actor: CombatParticipant,
    target: CombatParticipant,
    action: dict,
    head: dict | None,
    deps: dict,
) -> dict | None:
    for actions in action_registrations():
        if actions.weapon is not None:
            result = await actions.weapon(session, state, packet, actor, target, action, head, deps)
            if result is not None:
                return result
    return None


def weapon_refusal(state: CombatState, actor_id: str, action: dict, target_id: str) -> str | None:
    for actions in action_registrations():
        if actions.weapon_refusal is not None and (
            reason := actions.weapon_refusal(state, actor_id, action, target_id)
        ):
            return reason
    return None


def action_auto_hits(action: dict) -> bool:
    return any(hook.action_auto_hits is not None and hook.action_auto_hits(action) for hook in action_registrations())


def automatic_hit(state: CombatState, actor_id: str, action: dict, target_id: str | None, head: dict | None) -> bool:
    return any(
        actions.automatic_hit is not None and actions.automatic_hit(state, actor_id, action, target_id, head)
        for actions in action_registrations()
    )


def weapon_claimed(cursor: dict) -> bool:
    return any(a.weapon_claimed is not None and a.weapon_claimed(cursor) for a in action_registrations())


def weapon_target(
    state: CombatState, attacker: CombatParticipant, target: CombatParticipant, action: dict, cursor: dict
) -> tuple[CombatParticipant, dict]:
    for actions in action_registrations():
        if actions.weapon_target is not None:
            target, receipt = actions.weapon_target(state, attacker, target, action, cursor)
            if receipt:
                return target, receipt
    return target, {}


async def redirect_spell(
    session: SessionData,
    state: CombatState,
    caster: CombatParticipant,
    declaration: Declaration,
    *,
    queries: Any,
    conn: Any,
    progress: PacketRolls | None,
    receipts: list[dict],
) -> Declaration | None:
    hooks = [(family.key, hook) for family in action_families() if (hook := family.actions.spell_redirect) is not None]
    # Single-provider packets already store their progress at this level.
    cursors = progress.scope("redirect_providers") if progress is not None and len(hooks) > 1 else None
    for key, hook in hooks:
        redirected = await hook(
            session,
            state,
            caster,
            declaration,
            queries=queries,
            conn=conn,
            progress=cursors.scope(key) if cursors is not None else progress,
            receipts=receipts,
        )
        if redirected is None:
            return None
        declaration = redirected
    return declaration


def project_spell(
    state: CombatState,
    attacker: CombatParticipant,
    declaration: Declaration,
    spell: Spell,
    deliveries: list[dict] | None,
    steps: dict,
) -> tuple[Declaration | None, list[dict] | None, SpellInterception | None]:
    for actions in action_registrations():
        if actions.spell_projection is not None:
            return actions.spell_projection(state, attacker, declaration, spell, deliveries, steps)
    return declaration, deliveries, None


def terrain(legendary_kind: str | None = None) -> EncounterTerrain:
    if legendary_kind is not None:
        role = legendary_terrain(legendary_kind)
        if role is None:
            raise ValueError(f"No encounter terrain role claims legendary kind {legendary_kind!r}.")
        return role
    for actions in action_registrations():
        if actions.terrain is not None:
            return actions.terrain
    raise ValueError("No encounter terrain role is registered.")


def legendary_terrain(kind: object) -> EncounterTerrain | None:
    for actions in action_registrations():
        role = actions.terrain
        if role is not None and kind in role.legendary_kinds:
            return role
    return None
