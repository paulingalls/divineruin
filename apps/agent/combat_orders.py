"""Marshal order preflight, recipient validation, and resolution."""

import abilities
import ability_persistence
import combat_order_riders
import combat_yield
from combat_ability_gate import (
    COORDINATED_ASSAULT,
    DIRECT_STRIKE,
    MARSHAL_ORDERS,
    DeclaredAbility,
    declared_ability,
)
from combat_down import damage_target_unavailable
from combat_martial import pay
from combat_order_riders import FIELD_MEDIC
from combat_participant import CombatParticipant
from condition_sources import DeliveryRefused
from declarations import Declaration, DeclarationType
from patron_synergy_combat import grant_marshal_rally
from session_data import CombatState


def _order_targets(decl: Declaration) -> list[str]:
    return decl.target_ids or ([decl.target_id] if decl.target_id is not None else [])


def order_recipients(
    state: CombatState, actor: CombatParticipant, decl: Declaration, ability: abilities.Ability
) -> tuple[list[str], list[str]]:
    targets = _order_targets(decl)
    if ability.id == DIRECT_STRIKE:
        if len(targets) != 2:
            raise DeliveryRefused(f"{ability.name} requires one ally and one foe.")
        allies, foes = targets[:1], targets[1:]
    elif ability.id == COORDINATED_ASSAULT:
        if len(targets) != 2 or len(set(targets)) != len(targets):
            raise DeliveryRefused(f"{ability.name} requires two distinct allies.")
        allies, foes = targets, []
    else:
        if len(targets) != 1:
            raise DeliveryRefused(f"{ability.name} requires one ally.")
        allies, foes = targets, []

    for index, target_id in enumerate(targets):
        target = state.get_participant(target_id)
        if target is None:
            raise DeliveryRefused(f"{ability.name}: Unknown order target {target_id!r}.")
        if index < len(allies):
            if not target.is_ally:
                raise DeliveryRefused(f"{ability.name} requires an ally in the command slot.")
            if ability.id == FIELD_MEDIC and target.type != "player":
                raise DeliveryRefused(f"{ability.name} requires a player ally.")
            if target_id == actor.id:
                raise DeliveryRefused(f"{actor.name} cannot command themselves with {ability.name}.")
            if target.hp_current <= 0 or target.is_fallen:
                raise DeliveryRefused(f"{ability.name} requires a standing ally. {target.name} is unavailable.")
        else:
            if target.is_ally or target.is_structure:
                raise DeliveryRefused(f"{ability.name} requires a foe in the second slot.")
            if damage_target_unavailable(target):
                raise DeliveryRefused(f"{ability.name} requires a standing foe. {target.name} is unavailable.")
    return allies, foes


async def preflight_orders(state: CombatState, *, queries) -> None:
    from combat_ability import _gate_ability_condition

    for actor in state.participants:
        raw = state.pending_declarations.get(actor.id, {})
        if actor.type != "player" or raw.get("type") != DeclarationType.ABILITY:
            continue
        resolved = declared_ability(raw.get("action"))
        if resolved is None or resolved[0].id not in MARSHAL_ORDERS:
            continue
        ability, variant = resolved
        player = await queries.get_player(actor.id)
        if player is None:
            raise ValueError(f"Unknown player: {actor.id}")
        owned_elective = ability.ability_type == "elective" and await ability_persistence.owns_elective(
            actor.id, ability.id
        )
        if not abilities.owns_ability(player.get("class"), player["level"], ability, owns_elective=owned_elective):
            raise ValueError(f"{actor.name} hasn't learned {ability.name}.")
        _gate_ability_condition(player, ability, variant)


async def resolve_order(
    state: CombatState, actor: CombatParticipant, decl: Declaration, resolved: DeclaredAbility, *, conn, queries
) -> dict:
    ability = resolved[0]
    allies, foes = order_recipients(state, actor, decl, ability)
    await pay(actor.id, resolved, queries=queries, conn=conn)
    grant = await grant_marshal_rally(state, actor.id, allies[0], queries=queries, conn=conn)
    yield_receipt = {}
    if ability.id == DIRECT_STRIKE:
        yield_receipt = combat_yield.end(actor)
        rider = combat_order_riders.grant_direct_strike(state, actor.id, allies[0], foes[0])
    elif ability.id == COORDINATED_ASSAULT:
        rider = combat_order_riders.grant_coordinated_assault(state, actor.id, allies)
    elif ability.id == FIELD_MEDIC:
        rider = combat_order_riders.grant_field_medic(state, actor.id, allies[0])
    else:
        raise ValueError(f"No order rider for {ability.id}")
    return {
        **order_receipt(actor, decl, resolved, grant, effect_resolution="engine"),
        "order_rider_grant": rider,
        **yield_receipt,
    }


def order_receipt(
    actor: CombatParticipant,
    decl: Declaration,
    resolved: DeclaredAbility,
    grant: dict | None,
    *,
    effect_resolution: str,
) -> dict:
    ability, variant = resolved
    authored = variant or ability
    return {
        **({"rally_grant": grant} if grant is not None else {}),
        "actor_id": actor.id,
        "resolved": True,
        "declaration_type": "ability",
        "action": decl.action,
        "name": ability.name,
        "target_ids": _order_targets(decl),
        "effect_resolution": effect_resolution,
        "effect": authored.effect,
        "narration_cue": authored.narration_cue,
        "deducted": {"focus": authored.cost.focus, "stamina": authored.cost.stamina},
    }
