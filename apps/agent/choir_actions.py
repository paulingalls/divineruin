"""Structured Choir targets use the committed combat geometry."""

from functools import partial
from typing import Unpack

import choir_encounter
import combat_area
import combat_spatial
import condition_voice_rules
import encounter_facts
from combat_fate_rolls import packet_save
from combat_legendary_resistance import finalize_save
from condition_sources import DeliveryRefused, require_hostile_targets
from declarations import DeclarationType
from encounter_action_registry import SpecialActionDeps
from encounter_actions import action_kind
from encounter_registry import is_family_owner


def require_action_targets(state, actor, action: dict, declaration) -> None:
    if action.get("type") == "area":
        combat_area.require_targets(state, actor, action, declaration)
        return
    spatial = combat_spatial.require_spatial(state)
    origin = combat_spatial.position(spatial, actor.id)
    target = state.get_participant(declaration.target_id)
    if target is None:
        raise ValueError("Choir action requires a known participant target")
    if not combat_spatial.inside(origin, combat_spatial.position(spatial, target.id), action["reach"]):
        raise ValueError("Choir target is outside the authored range")


def guard_voice(state, actor, decl) -> None:
    from choir_effects import suppressed
    from spell_voice_rules import require_speech

    if is_family_owner(choir_encounter.KEY, actor.creature_id) and decl.type in (
        DeclarationType.ATTACK,
        DeclarationType.ABILITY,
    ):
        if suppressed(actor):
            raise DeliveryRefused("Choir abilities are suppressed")
        require_speech(state, actor.id)
        action = next((a for a in actor.action_pool if a["name"].lower() == (decl.action or "").lower()), None)
        if action is not None and action_kind(action) == "charm":
            target = state.get_participant(decl.target_id or actor.id)
            if target is not None and condition_voice_rules.no_spoken_buffs(
                target.conditions, state=state, actor_id=target.id
            ):
                raise DeliveryRefused("Melody target cannot hear the voice")
        if action is not None and "resolution" in action:
            require_action_targets(state, actor, action, decl)
            if action.get("type") == "area":
                require_hostile_targets(state, actor, decl.target_ids or [decl.target_id or actor.id], area=True)


async def resolve_effect(
    session, state, actor, action, declaration, *, reaction_save_advantage=False, progress=None, head=None
):
    import check_resolution_save
    from choir_effects import inflict_silence
    from combat_action_availability import begin_execution
    from combat_condition_landing import _land_condition_on_one
    from dice import roll
    from spell_voice_rules import require_speech

    require_speech(state, actor.id)
    target = state.get_participant(declaration.target_id or actor.id)
    if target is None:
        raise ValueError("Choir effect requires a known participant")
    if action["kind"] == "silence":
        begin_execution(state, actor, action, declaration)
        return inflict_silence(state, actor, action, declaration)
    if target.is_fallen or target.is_dead:
        return {"actor_id": actor.id, "resolved": False, "reason": "Melody target unavailable"}
    if head is None or "execution_receipt" not in head:
        begin_execution(state, actor, action, declaration, head)
    save = await packet_save(
        progress,
        session,
        target.id,
        "charmed",
        partial(
            check_resolution_save.roll_participant_save,
            target,
            action["save"],
            action["dc"],
            "charmed",
            bonus_dice_eligible=False,
            advantage=reaction_save_advantage,
            combat_state=state,
            originating_participant_id=actor.id,
        ),
        state=state,
    )
    if save is None:
        return {}
    encounter_facts.record_party_attack(state, actor, target)
    if not save.success:
        duration = roll(action["duration_dice"]).total
        save = finalize_save(state, target, save, failed_conditions=("charmed",) if duration else ())
    else:
        duration = 0
    save_fields = save.receipt_fields(target.id, prefix="save_")
    del save_fields["save_type"], save_fields["save_roll"], save_fields["save_total"], save_fields["save_dc"]
    result = {"actor_id": actor.id, "resolved": True, **save_fields}
    if reaction_save_advantage and save.advantage_applied:
        result["save_advantage"] = True
    if not save.success:
        landed = _land_condition_on_one(state, target.id, actor, "charmed", actor.id, packet=result, duration=duration)
        if landed:
            for condition in target.conditions:
                if condition["type"] == "charmed":
                    condition["choir_melody"] = True
            result.update(condition_inflicted="charmed", duration=duration)
    return result


async def resolve_special(session, state, actor, action: dict, declaration, **deps: Unpack[SpecialActionDeps]) -> dict:
    return await resolve_effect(
        session,
        state,
        actor,
        action,
        declaration,
        reaction_save_advantage=deps["reaction_save_advantage"],
        progress=deps["progress"],
        head=deps["head"],
    )
