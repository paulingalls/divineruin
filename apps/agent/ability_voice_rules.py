"""Closed delivery policies for the authored ability corpus."""

from __future__ import annotations

from enum import StrEnum
from typing import TYPE_CHECKING, cast

from abilities import get_ability
from reaction_catalog import get_reaction
from reaction_windows import STRIKE_STAGES

if TYPE_CHECKING:
    from session_data import CombatState

from communication_voice_rules import CommunicationKind, DeliveryRefused, can_hear, require_delivery, require_source


class DeliveryPolicy(StrEnum):
    BOTH = "both"
    NEITHER = "neither"
    SOURCE = "source"
    PREPARATION = "preparation"
    HEARING = "hearing"
    SPELL = "spell"


DISSONANT_WHISPER = "bard_dissonant_whisper"
IMPLANT_DOUBT = "whisper_implant_doubt"

CONTESTED = frozenset({"marshal_countermand", "spy_plausible_deniability", "diplomat_objection"})


def policy(ability_id: str) -> DeliveryPolicy:
    return DeliveryPolicy(get_ability(ability_id).voice_class)


def reaction_recipient(ability_id: str, window: dict | None) -> str:
    policy(ability_id)
    if not isinstance(window, dict) or window.get("stage") not in STRIKE_STAGES:
        raise ValueError("Malformed reaction delivery window")
    key = "actor_id" if ability_id in CONTESTED or ability_id == DISSONANT_WHISPER else "target_id"
    recipient = window.get(key)
    if not isinstance(recipient, str) or not recipient:
        raise ValueError(f"Reaction delivery window requires {key}")
    return recipient


def require_ability_delivery(
    ability_id: str,
    state: CombatState | None,
    speaker_id: str,
    recipient_ids: list[str],
    *,
    rows: dict | None = None,
) -> None:
    ability = get_ability(ability_id)
    requirement = DeliveryPolicy(ability.voice_class)
    if requirement is DeliveryPolicy.SPELL:
        import spells
        from combat_voice_rules import guard_spell

        guard_spell(
            state,
            speaker_id,
            spells.get_spell(cast(str, ability.spell_id)),
            target_ids=recipient_ids if len(recipient_ids) > 1 else None,
            target_id=recipient_ids[0] if len(recipient_ids) == 1 else None,
        )
    elif requirement is DeliveryPolicy.BOTH:
        require_delivery(CommunicationKind.SPOKEN, state, speaker_id, recipient_ids, rows=rows)
    elif requirement in (DeliveryPolicy.SOURCE, DeliveryPolicy.PREPARATION):
        require_source(state, speaker_id, rows=rows)
    elif requirement is DeliveryPolicy.HEARING:
        for recipient_id in recipient_ids:
            if not can_hear(state, recipient_id, rows=rows):
                raise DeliveryRefused(f"{recipient_id} cannot hear the ability")


def reaction_effect_eligible(state: CombatState, head: dict, spend: dict) -> bool:
    if get_reaction(spend["ability_id"]).spell is not None:
        return True
    requirement = policy(spend["ability_id"])
    if requirement not in (DeliveryPolicy.BOTH, DeliveryPolicy.HEARING):
        return True
    ability_id = spend["ability_id"]
    against_attacker = ability_id in CONTESTED or ability_id == DISSONANT_WHISPER
    recipient = head["actor_id"] if against_attacker else head["declaration"].get("target_id")
    return can_hear(state, recipient)
