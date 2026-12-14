"""Harmonic Shield changes the effective declaration before the single real cast."""

from dataclasses import replace
from functools import partial

import check_resolution_save
import db_queries
import spells
from choir_effects import suppressed, unavailable_reason
from combat_fate_rolls import packet_save
from combat_participant import CombatParticipant
from condition_restrictions import cannot_act, no_reactions
from spell_voice_rules import is_silenced


def ready(actor: CombatParticipant) -> bool:
    return (
        not actor.is_fallen
        and not actor.is_dead
        and not cannot_act(actor.conditions)
        and not no_reactions(actor.conditions)
    )


def automatic_reaction(actor: CombatParticipant) -> dict | None:
    action = actor.choir_reaction
    if action is None:
        return None
    return {
        "id": action["name"],
        "kind": "spell_redirect",
        "available": ready(actor) and unavailable_reason(actor) is None and not actor.choir_silence_exposed,
    }


async def effective_declaration(
    session, state, caster, declaration, *, progress=None, receipts=None, queries=db_queries, conn=None
):
    spell = spells.get_spell(declaration.action)
    if not spell.verbal:
        return declaration
    if not declaration.target_id and not declaration.target_ids and (spell.combat_damage or {}).get("optional_target"):
        return declaration
    targets = (
        spells.normalize_target_list(spell, declaration.target_id, declaration.target_ids)
        if declaration.target_ids is not None
        else [declaration.target_id or caster.id]
    )
    redirected = progress.steps.setdefault("targets", []) if progress is not None else []
    for target_id in targets[len(redirected) :]:
        target = state.get_participant(target_id)
        if (
            target is not None
            and target.choir_reaction is not None
            and ready(target)
            and not suppressed(target)
            and not is_silenced(state, target.id)
        ):
            action = target.choir_reaction
            save = await packet_save(
                progress,
                session,
                caster.id,
                action["name"],
                partial(
                    check_resolution_save.roll_participant_save,
                    caster,
                    action["save"],
                    action["dc"],
                    action["name"],
                    bonus_dice_eligible=False,
                    combat_state=state,
                    originating_participant_id=target.id,
                ),
                state=state,
                queries=queries,
                conn=conn,
            )
            if save is None:
                return None
            if receipts is not None and save.has_receipt():
                receipt = save.receipt_fields(caster.id)
                del receipt["save_type"]
                receipts.append({"target_id": target.id, **receipt})
            if not save.success:
                target_id = caster.id
        redirected.append(target_id)
    if declaration.target_ids is not None:
        normalized = spells.normalize_target_list(spell, None, list(dict.fromkeys(redirected)))
        return replace(declaration, target_id=None, target_ids=normalized)
    return replace(declaration, target_id=redirected[0])
