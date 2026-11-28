"""Shared cast orchestration and resource persistence."""

from typing import cast

from livekit.agents.llm import ToolError

import ability_persistence
import cast_modifiers
import character_spells
import combat_hollow_resonance
import concealment
import concentration_break
import condition_produce
import conditions
import db_content_queries
import db_mutations_concentration
import db_mutations_conditions
import db_mutations_resonance
import db_queries
import dice
import hollow_echo as hollow_echo_mod
import hollow_echo_events
import leveling
import patron_cast_context
import racial_resonance
import resonance as resonance_mod
import resonance_events
import spell_cast_core
import spell_invisibility
import spell_item_resolution
import spells
import vaelti_echo_warning
import veil_ward as veil_ward_mod
import veythar_wellspring
import ward_resolution
from combat_terrain import resolve_terrain
from condition_catalog import INVISIBLE
from party_state import PartyMember
from session_data import CombatState, SessionData
from spell_cast_effects import _finish_cast
from spell_cast_result import CastResult
from spell_cast_validation import _prepare_cast


async def _resolve_cast(
    session: SessionData,
    spell_id: str,
    *,
    conn,
    caster: PartyMember | None = None,
    revalidate_actor: bool = False,
    prepared_reaction: bool = False,
    target_id: str | None = None,
    target_ids: list[str] | None = None,
    condition: str | None = None,
    player: dict | None = None,
    combat_state: CombatState | None = None,
    suppress_resonance_changed: bool = False,
    queries_mod=db_queries,
    content_mod=db_content_queries,
    persistence_mod=ability_persistence,
    resonance_mutations_mod=db_mutations_resonance,
    resonance_events_mod=resonance_events,
    spells_mod=spells,
    resonance=resonance_mod,
    leveling_mod=leveling,
    veil_ward=veil_ward_mod,
    ward_resolution_mod=ward_resolution,
    hollow_echo=hollow_echo_mod,
    dice_mod=dice,
    echo_events_mod=hollow_echo_events,
    racial_mod=racial_resonance,
    vaelti_warning_mod=vaelti_echo_warning,
    concentration_mutations_mod=db_mutations_concentration,
    conditions_mod=conditions,
    conditions_mutations_mod=db_mutations_conditions,
    condition_produce_mod=condition_produce,
    character_spells_mod=character_spells,
) -> CastResult:
    """Resolve a cast within the caller's transaction.

    Callers sync the caster's resonance, concentration, and mastery mirrors and
    flush result events only after commit, so rollback leaves those untouched.
    Combat resonance instead stages on the supplied working combat state.

    Combat supplies its locked player row and suppresses the resonance push
    because WRAP owns the authoritative HUD update. OOC locks its own rows.
    """
    caster = caster or session.party.primary
    spell, player, target_ids, item_target, locked_rows, heal_rows, cleanse = await _prepare_cast(
        session,
        caster,
        spell_id,
        conn=conn,
        player=player,
        combat_state=combat_state,
        target_id=target_id,
        target_ids=target_ids,
        condition=condition,
        content_mod=content_mod,
        spells_mod=spells_mod,
        condition_produce_mod=condition_produce_mod,
        queries_mod=queries_mod,
        character_spells_mod=character_spells_mod,
        prepared_reaction=prepared_reaction,
    )
    player_id = caster.player_id
    race = player.get("race")
    patron = (player.get("divine_favor") or {}).get("patron")
    current_focus = (player.get("focus") or {}).get("current", 0)
    wellspring_armed = veythar_wellspring.state(player).get("armed", False)
    patron_modifiers = cast_modifiers.patron_modifiers(patron)

    terrain = (
        await resolve_terrain(session, combat_state=combat_state, content_mod=content_mod)
        if spell.source == "primal" or any(m["applies_to"] == "natural_ground" for m in patron_modifiers)
        else None
    )
    # An active Veil Ward halves generated Resonance. Resolved from the DB, never the in-memory
    # mirror: expiry is lazy, so a lapsed or walked-away-from ward would otherwise halve casts forever.
    ward_active = (
        await ward_resolution_mod.resolve_scope_ward(session, conn=conn, combat_state=combat_state) is not None
    )

    active_combat = combat_state or session.combat_state
    hollow_bonus = combat_hollow_resonance.cast_bonus(active_combat, caster, spell)
    patron_steps = sum(m["value"] for m in patron_modifiers if m["kind"] == "primal_multiplier_steps")

    def generation(steps: int) -> int:
        try:
            korath_reduction = (
                cast(int, racial_mod.get_racial_resonance_modifier("korath", "primal_reduction"))
                if race == "korath" and spell.source == "primal"
                else 0
            )
            return spell_cast_core.generated_resonance(
                spell,
                race=race,
                terrain=terrain,
                korath_reduction=korath_reduction,
                patron_steps=steps,
                hollow_bonus=hollow_bonus,
                ward_active=ward_active,
            )
        except ValueError as e:
            raise ToolError(f"Cannot cast {spell.name}: {e}") from e

    adjusted_generation, patron_resonance, facts = await patron_cast_context.apply_patron(
        generation(patron_steps),
        generation(0),
        patron,
        session,
        player,
        player_id=player_id,
        terrain=terrain,
        conn=conn,
        queries_mod=queries_mod,
        spell=spell,
        combat_state=combat_state,
        target_id=target_id,
        target_ids=target_ids,
    )

    plan = spell_cast_core.cast_cost(
        spell,
        focus=current_focus,
        resonance=caster.resonance.current,
        patron_adjusted_generation=adjusted_generation,
        race=race,
        concentration=caster.concentration,
        flickering_bonus=caster.resonance.flickering_bonus,
        in_combat=session.in_combat,
        human_decay_bonus=(
            cast(int, racial_mod.get_racial_resonance_modifier("human", "decay_bonus")) if race == "human" else 0
        ),
        hollow_combat_total=combat_hollow_resonance.working_total(combat_state, player_id),
        wellspring_armed=wellspring_armed,
        combat_id=active_combat.combat_id if active_combat is not None else None,
        round_number=active_combat.round_number if active_combat is not None else None,
    )

    concealment_packet = None
    combat_spell_attack = combat_state is not None and (spell.combat_damage or {}).get("resolution") == "attack"
    if concealment.is_concealed(player) and not combat_spell_attack:
        if revalidate_actor:
            session.validate_acting_player(player_id)
        concealment_packet = await concealment.transition(player_id, player, False, ended_by="cast", conn=conn)

    visibility_receipt = {}
    if spell.hostile and not combat_spell_attack:
        if combat_state is not None:
            actor = combat_state.get_participant(player_id)
            assert actor is not None
            visibility_receipt = spell_invisibility.reveal_invisible(actor)
        elif conditions_mod.has_condition(player.get("conditions") or [], INVISIBLE):
            if revalidate_actor:
                session.validate_acting_player(player_id)
            await conditions_mutations_mod.remove_player_conditions(player_id, (INVISIBLE,), conn=conn)
            visibility_receipt = {"condition_removed": INVISIBLE}

    purified = None
    if item_target is not None:
        purified = await spell_item_resolution.purify_item(
            session, item_target, conn, caster_id=player_id, revalidate_actor=revalidate_actor
        )
    if plan.focus_cost > 0:
        if revalidate_actor:
            session.validate_acting_player(player_id)
        await persistence_mod.update_player_resources(player_id, focus=plan.focus_after, conn=conn)

    if plan.new_resonance is not None:
        if revalidate_actor:
            session.validate_acting_player(player_id)
        await resonance_mutations_mod.update_player_resonance(player_id, plan.new_resonance, conn=conn)
        combat_hollow_resonance.stage_total(combat_state, player_id, plan.new_resonance)

    if plan.concentration is not None:
        if revalidate_actor:
            session.validate_acting_player(player_id)
        if (prior_spell_id := plan.release_spell_id) is not None:
            prior = spells_mod.get_spell(prior_spell_id)
            if prior.applies_condition is not None:
                await concentration_break.release_persisted_spell_conditions(
                    combat_state, prior_spell_id, prior.applies_condition, player_id, conn=conn, locked_rows=locked_rows
                )
            if combat_state is not None:
                concentration_break.remove_owned_spell_conditions(
                    combat_state, prior_spell_id, player_id, applied=prior.applies_condition
                )
        await concentration_mutations_mod.update_player_concentration(player_id, plan.concentration, conn=conn)

    result = await _finish_cast(
        session=session,
        spell_id=spell_id,
        spell=spell,
        player=player,
        caster=caster,
        target_id=target_id,
        target_ids=target_ids,
        conn=conn,
        generated=plan.generated,
        effective_resonance=plan.effective_resonance,
        new_resonance=plan.new_resonance,
        state=plan.band,
        concentration_update=plan.concentration,
        ward_active=ward_active,
        patron=patron,
        race=race,
        terrain=terrain,
        first_stay=facts.first_stay,
        wrongdoing=facts.wrongdoing,
        patron_resonance=patron_resonance,
        concealment_packet=concealment_packet,
        purified=purified,
        locked_rows=locked_rows,
        heal_rows=heal_rows,
        cleanse=cleanse,
        revalidate_actor=revalidate_actor,
        suppress_resonance_changed=suppress_resonance_changed,
        resonance=resonance,
        resonance_events_mod=resonance_events_mod,
        veil_ward=veil_ward,
        dice_mod=dice_mod,
        hollow_echo=hollow_echo,
        racial_mod=racial_mod,
        vaelti_warning_mod=vaelti_warning_mod,
        echo_events_mod=echo_events_mod,
        leveling_mod=leveling_mod,
        condition_produce_mod=condition_produce_mod,
        queries_mod=queries_mod,
        conditions_mod=conditions_mod,
        conditions_mutations_mod=conditions_mutations_mod,
    )
    result.packet.update(visibility_receipt)
    if plan.focus_saved > 0:
        echo = veythar_wellspring.cast_receipt(plan.focus_saved, plan.ordinary_generation, plan.generated)
        result.packet["wellspring_echo"] = echo
        result.packet["dm_cue"] = veythar_wellspring.describe_cast(echo)
        if combat_state is None:
            if revalidate_actor:
                session.validate_acting_player(player_id)
            await veythar_wellspring.settle(player_id, conn=conn)
            result.events.append(lambda: veythar_wellspring.publish_spend(session, player_id))
    return result
