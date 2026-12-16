from __future__ import annotations

from typing import TYPE_CHECKING

import abilities
import ability_participant_registry
import ability_variants
import combat_spatial
from ability_variants import AbilityVariant
from combat_order_riders import COORDINATED_ASSAULT as COORDINATED_ASSAULT
from combat_order_riders import DIRECT_STRIKE as DIRECT_STRIKE
from combat_order_riders import FIELD_MEDIC, SACRIFICE_PLAY
from communication_voice_rules import can_hear
from patron_synergy_heal import INSPIRE, INSPIRE_HEAL

if TYPE_CHECKING:
    from combat_participant import CombatParticipant
    from combat_state import CombatState

DEVASTATING_STRIKE = "warrior_devastating_strike"
BLADE_FLURRY = "rogue_blade_flurry"
SINGLE_TARGET_WEAPON_ABILITIES = (DEVASTATING_STRIKE, BLADE_FLURRY)
CLEAVING_BLOW = "warrior_cleaving_blow"
WHIRLWIND = "warrior_whirlwind"
MULTI_TARGET_WEAPON_ABILITIES = (CLEAVING_BLOW, WHIRLWIND)
SHIELD_BASH = "warrior_shield_bash"
DIRTY_TRICK = "rogue_dirty_trick"
TAUNT = "warrior_taunt"
WAR_CRY = "warrior_war_cry"
MARSHAL_WAR_CRY = "marshal_war_cry"
WAR_CRIES = frozenset({WAR_CRY, MARSHAL_WAR_CRY})
SHIELD_BASH_RIDER = "shield_bash"
CRIPPLING_STRIKE = "rogue_crippling_strike"
CRIPPLING_STRIKE_RIDER = "crippling_strike"
EXPLOIT_WEAKNESS = "rogue_exploit_weakness"
QUICK_FINGERS = "rogue_quick_fingers"
QUICK_FINGERS_RIDER = "quick_fingers"
QUICK_FINGERS_MODES = ("steal", "plant", "swap")
CUNNING_ACTION = "rogue_cunning_action"
CUNNING_RIDERS = ("dash", "hide", "disengage")
RECKLESS_ASSAULT_RIDER = "reckless_assault"
ELECTIVE_ATTACK_RIDERS = {
    "precision_strike": "warrior_precision_strike",
    RECKLESS_ASSAULT_RIDER: "warrior_reckless_assault",
}

ELECTIVE_RIDER_ABILITIES = frozenset((*ELECTIVE_ATTACK_RIDERS.values(), CRIPPLING_STRIKE, QUICK_FINGERS))

IRON_STANCE_ABILITY = "warrior_iron_stance"
VANISH = "rogue_vanish"
SMOKE_BOMB = "rogue_smoke_bomb"
SHADOW_STEP = "rogue_shadow_step"
SECOND_WIND = "warrior_second_wind"
RALLYING_SHOUT = "warrior_rallying_shout"

MARSHAL_RALLY = "marshal_rally"
REPOSITION = "marshal_reposition"
REPOSITION_FEET = 15

MARSHAL_ORDERS = frozenset(
    {
        DIRECT_STRIKE,
        REPOSITION,
        COORDINATED_ASSAULT,
        FIELD_MEDIC,
        SACRIFICE_PLAY,
    }
)

DeclaredAbility = tuple[abilities.Ability, AbilityVariant | None]


def declared_ability(action: str | None) -> DeclaredAbility | None:
    if action is None:
        return None
    if action == INSPIRE_HEAL:
        return abilities.get_ability(INSPIRE), None
    try:
        return abilities.get_ability(action), None
    except ValueError:
        pass
    try:
        variant = ability_variants.get_ability_variant(action)
    except ValueError:
        return None
    return abilities.get_ability(variant.ability_id), variant


def combat_ability(ability: abilities.Ability) -> bool:
    return (
        ability.spell_id is not None
        or ability.applies_condition is not None
        or ability_participant_registry.runtime_for_action(ability.id) is not None
        or ability.id
        in (
            SECOND_WIND,
            VANISH,
            SMOKE_BOMB,
            SHADOW_STEP,
            EXPLOIT_WEAKNESS,
            MARSHAL_RALLY,
            *SINGLE_TARGET_WEAPON_ABILITIES,
            *MULTI_TARGET_WEAPON_ABILITIES,
        )
        or ability.id in MARSHAL_ORDERS
    )


def war_cry_targets(state: CombatState, actor: CombatParticipant, ability_id: str) -> list[str]:
    hearing_foes = [
        participant.id
        for participant in state.participants
        if not participant.is_ally
        and not participant.is_structure
        and not participant.is_fallen
        and can_hear(state, participant.id)
    ]

    if ability_id == MARSHAL_WAR_CRY:
        spatial = combat_spatial.require_spatial(state)
        origin = combat_spatial.position(spatial, actor.id)
        return [
            target_id
            for target_id in hearing_foes
            if combat_spatial.inside(origin, combat_spatial.position(spatial, target_id), 30)
        ]
    return hearing_foes


def attack_recipe(ability_id: str) -> dict[str, str | list[str]] | None:
    if ability_id == CUNNING_ACTION:
        return {"kind": "attack", "riders": list(CUNNING_RIDERS)}
    if ability_id == SHIELD_BASH:
        return {"kind": "attack", "rider": SHIELD_BASH_RIDER}
    if ability_id == CRIPPLING_STRIKE:
        return {"kind": "attack", "rider": CRIPPLING_STRIKE_RIDER}
    if ability_id == QUICK_FINGERS:
        return {
            "kind": "attack",
            "rider": QUICK_FINGERS_RIDER,
            "weapon": "melee",
            "quick_fingers_mode": list(QUICK_FINGERS_MODES),
            "quick_fingers_item": "Use an owned inventory selector for plant or swap. Use an empty string for steal.",
        }
    for rider, elective_id in ELECTIVE_ATTACK_RIDERS.items():
        if ability_id == elective_id:
            return {"kind": "attack", "rider": rider}
    return None


def require_rally_target(actor_id: str, target_id: str | None, eligible_ids: set[str]) -> None:
    if target_id is None or target_id == actor_id or target_id not in eligible_ids:
        raise ValueError("Rallying Shout requires one standing ally.")
