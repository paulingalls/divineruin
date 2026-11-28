"""Spell knowledge, resource gates, and target preparation."""

from livekit.agents.llm import ToolError

import cast_modifiers
import combat_spell_heal
import combat_voice_rules
import db_mutations_conditions
import patron_echo_choice
import spell_condition_cleanse
import spell_invisibility
import spell_item_resolution
import spell_knowledge
import spells
import veythar_wellspring
import wild_shape
from condition_catalog import CONDITION_CATALOG, INVISIBLE
from condition_produce import resolve_effective_targets
from declarations import Declaration, DeclarationType
from party_state import PartyMember
from patron_synergy_heal import mage_warding_spell
from resource_costs import gate_pool
from session_data import CombatState, SessionData
from spell_cast_core import effective_focus_cost
from tool_support import _validate_id


def _gate_spell(
    player: dict, spell_id: str, known_spell_ids: frozenset[str], *, spells_mod=spells, prepared_reaction: bool = False
):
    """Require spell knowledge and affordable Focus before either cast path writes."""
    patron_echo_choice.gate(player)
    try:
        spell = spells_mod.get_spell(spell_id)
    except ValueError as e:
        raise ToolError(str(e)) from e
    if not prepared_reaction and spell.reaction_window is not None:
        raise ToolError(f"{spell.name} is cast as a reaction during its open combat window.")
    if prepared_reaction and spell.reaction_window is None:
        raise ToolError(f"{spell.name} has no reaction window.")
    if spell.id not in known_spell_ids:
        raise ToolError(f"{spell.id} isn't a spell you know")
    armed = veythar_wellspring.state(player).get("armed", False)
    gate_pool(player, "focus", effective_focus_cost(spell.focus_cost, wellspring_armed=armed), label=spell.name)
    return spell


REVIVAL_SPELL_IDS = frozenset({"divine_revivify"})


def revivify_refused(character_data: dict) -> bool:
    return bool(character_data.get("hollow_killed"))


async def _prepare_cast(
    session: SessionData,
    caster: PartyMember,
    spell_id: str,
    *,
    conn,
    player: dict | None,
    combat_state: CombatState | None,
    target_id: str | None,
    target_ids: list[str] | None,
    condition: str | None,
    content_mod,
    spells_mod,
    condition_produce_mod,
    queries_mod,
    character_spells_mod,
    prepared_reaction: bool = False,
):
    """Validate the cast and prepare targets before any resource write."""
    _validate_id(spell_id, "spell_id")
    item_target = await spell_item_resolution.resolve_item_target(
        session, spell_id, target_id, target_ids, phase=player is not None, content=content_mod
    )
    if target_ids is not None:
        for tid in target_ids:
            _validate_id(tid, "target_id")
    player_id = caster.player_id

    try:
        voice_spell = spells_mod.get_spell(spell_id)
        if voice_spell.wild_shape is not None and combat_state is None:
            raise ToolError(wild_shape.activation_refusal(in_combat=session.in_combat))
        combat_voice_rules.guard_spell(
            combat_state if combat_state is not None else session.combat_state,
            player_id,
            voice_spell,
            target_id,
            target_ids,
        )
    except ValueError as e:
        raise ToolError(str(e)) from e

    from combat_turn_undead import TURN_UNDEAD

    if spell_id == TURN_UNDEAD and combat_state is None:
        if session.in_combat:
            raise ToolError(f"{voice_spell.name} is cast in combat with declare_phase")
        raise ToolError(f"{voice_spell.name} needs combat targets.")

    condition_kind = voice_spell.applies_condition
    if combat_state is None and (
        voice_spell.save_condition is not None
        or (condition_kind is not None and CONDITION_CATALOG[condition_kind].clearance == "start_of_caster_next_turn")
    ):
        raise ToolError(f"{voice_spell.name} is cast in combat with declare_phase")

    if combat_state is None and session.combat_state is not None:
        spell_invisibility.guard_direct_cast(session.combat_state, voice_spell, player_id, target_id, target_ids)

    prior_spell_id = caster.concentration.spell_id
    prior = spells_mod.get_spell(prior_spell_id) if voice_spell.concentration and prior_spell_id is not None else None
    if (
        combat_state is None
        and session.in_combat
        and prior is not None
        and (prior.save_condition is not None or prior.applies_condition is not None)
    ):
        raise ToolError(f"{voice_spell.name} is cast in combat with declare_phase")

    is_cleanse = spell_id == spell_condition_cleanse.GREATER_RESTORATION
    if (voice_spell.heal is not None or is_cleanse) and combat_state is None and session.in_combat:
        raise ToolError(f"{voice_spell.name} is cast in combat with declare_phase")
    cleanse_target_id = None
    if is_cleanse:
        try:
            cleanse_target_id = spell_condition_cleanse.single_target(player_id, target_id, target_ids)
        except ValueError as e:
            raise spell_condition_cleanse.CleanseRefused(str(e)) from e
    heal = voice_spell.heal if combat_state is None else None
    locked_rows: dict[str, dict] | None = None
    if player is None:
        produces_ooc = not session.in_combat and (
            voice_spell.applies_condition is not None or mage_warding_spell(voice_spell)
        )
        lock_target_ids = (
            session.party.member_ids if heal is not None and heal["recipients"] == "all_allies" else target_ids
        )
        prior_recipients = (
            await db_mutations_conditions.sustaining_recipient_ids(
                prior.id, prior.applies_condition, player_id, conn=conn
            )
            if prior is not None and prior.applies_condition is not None
            else ()
        )
        locked_rows, player = await condition_produce_mod.lock_ooc_caster_and_targets(
            produces_ooc=produces_ooc or item_target is not None or heal is not None or is_cleanse,
            player_id=player_id,
            target_id=item_target[0] if item_target else target_id,
            target_ids=lock_target_ids,
            party_member_ids=session.party.member_ids,
            prior_recipient_ids=prior_recipients,
            queries_mod=queries_mod,
            conn=conn,
        )
        assert player is not None
    else:
        player = await queries_mod.get_player(player_id, for_update=True, conn=conn)
        if player is None:
            raise ToolError(f"Unknown player: {player_id}")

    known_rows = await character_spells_mod.get_known(player_id, conn=conn)
    known_spell_ids = spell_knowledge.castable_spell_ids(player.get("class"), (row["spell_id"] for row in known_rows))
    spell = _gate_spell(player, spell_id, known_spell_ids, spells_mod=spells_mod, prepared_reaction=prepared_reaction)

    if spell_id in REVIVAL_SPELL_IDS:
        if target_id is not None and target_id != player_id:
            gate_row = await queries_mod.get_player(target_id, conn=conn)
            if gate_row is None:
                raise ToolError(f"Unknown target: {target_id}")
        else:
            gate_row = player
        if revivify_refused(gate_row):
            raise ToolError(f"{spell_id} cannot reach the corpse — it is Hollow-killed.")
    patron = (player.get("divine_favor") or {}).get("patron")
    try:
        cast_modifiers.patron_modifiers(patron)
    except ValueError as e:
        raise ToolError(str(e)) from e

    cleanse = None
    if cleanse_target_id is not None:
        if combat_state is None:
            assert locked_rows is not None
            cleanse = spell_condition_cleanse.exploration_target(cleanse_target_id, player, locked_rows, condition)
        else:
            declaration = Declaration(
                type=DeclarationType.ABILITY, target_id=cleanse_target_id, argument_type=condition or ""
            )
            cleanse = await spell_condition_cleanse.prepare_combat(
                session, combat_state, player_id, declaration, queries=queries_mod, conn=conn, lock=True
            )

    heal_rows = None
    try:
        if heal is not None:
            assert locked_rows is not None
            heal_rows = combat_spell_heal.exploration_recipients(
                spell, heal, player_id, player, target_id, target_ids, locked_rows
            )
            if target_ids is not None:
                target_ids = list(heal_rows)
        elif target_ids is not None:
            target_ids = spells_mod.normalize_target_list(spell, target_id, target_ids)
    except ValueError as e:
        raise ToolError(str(e)) from e
    if combat_state is not None and spell.applies_condition == INVISIBLE:
        for recipient_id in resolve_effective_targets(target_ids, target_id, self_value=player_id):
            recipient = combat_state.get_participant(recipient_id)
            assert recipient is not None
            spell_invisibility.require_clear_outline(recipient)
    return spell, player, target_ids, item_target, locked_rows, heal_rows, cleanse
