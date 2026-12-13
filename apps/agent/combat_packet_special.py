"""Resolve registered and core actions before weapon movement and rolls."""

from typing import Unpack

import encounter_action_registry
from combat_action_availability import begin_execution
from combat_enemy_active import resolve_active
from encounter_action_registry import SpecialActionDeps
from encounter_actions import action_kind


async def resolve(
    session, state, attacker, action: dict, decl, *, replay: bool, **deps: Unpack[SpecialActionDeps]
) -> dict | None:
    if not replay and (reason := encounter_action_registry.range_refusal(state, attacker, action, decl)):
        return {"actor_id": attacker.id, "resolved": False, "reason": reason}
    special = await encounter_action_registry.resolve_special(session, state, attacker, action, decl, **deps)
    if special is not None:
        return special
    if not attacker.is_ally and action_kind(action) in ("healing", "prepare_attack"):
        return resolve_active(state, attacker, begin_execution(state, attacker, action, decl), decl)
    return None
