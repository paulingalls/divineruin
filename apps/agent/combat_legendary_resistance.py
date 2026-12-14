"""Resolve the automatic Legendary Resistance save override."""

from collections.abc import Iterable
from dataclasses import replace

import combat_recharge
from check_resolution_save import SavingThrowResult
from combat_condition_landing import can_land_condition
from combat_participant import CombatParticipant
from combat_state import CombatState
from encounter_registry import grants_legendary_resistance


def finalize_save(
    state: CombatState,
    target: CombatParticipant,
    result: SavingThrowResult,
    *,
    failed_conditions: Iterable[str] = (),
    failed_damage: int = 0,
) -> SavingThrowResult:
    if not grants_legendary_resistance(target) or not target.is_standing or result.success:
        return result
    action = combat_recharge.LEGENDARY_RESISTANCE
    if not combat_recharge.available(target, action):
        return result
    # Decision (3) spends on a failure that would APPLY a condition; one already held is not applied.
    held = {condition["type"] for condition in target.conditions}
    if 4 * failed_damage < target.hp_current and not any(
        condition not in held and can_land_condition(state, target, condition) for condition in failed_conditions
    ):
        return result
    combat_recharge.spend(target, action, state.round_number)
    return replace(
        result,
        success=True,
        effect_applied=None,
        narrative_hint=f"{target.name} succeeds using {action['name']}.",
        success_override=action["name"],
    )
