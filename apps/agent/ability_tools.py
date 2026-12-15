"""Archetype ability activation tool for the DM agent (M2.2).

_request_ability_activation_impl validates a character's Stamina/Focus against an
ability's cost, deducts on success, rejects via ToolError when insufficient, and
returns the ability's narration_cue for the DM to voice. It enters via
activate_tools.activate (M25 Phase-5 story-002 folded the standalone
request_ability_activation @function_tool wrapper into it).

Cost is a {stamina, focus, scaling} object (decision m22-cost-object-schema).
Variable/pool-cost abilities (Lay on Hands, Divine Smite) carry cost{0,0} with the
real cost in the free-text scaling field. The tool always surfaces scaling as
variable_cost so the DM tracks the pool/variable portion — a scaling-bearing
ability is NEVER reported as a plain free activation (resolves concern
7b34ebf86b57). An IN-COMBAT reaction first validates its OPEN Beat-3 window and preflights the
held-action binding, then activates the resource transaction, then installs the prepared spend.
A refusal must deduct neither resources nor the round's reaction (test_reaction_refused_by_cost_*).
"""

import copy
import json
import logging

from livekit.agents.llm import ToolError
from livekit.agents.voice import RunContext

import abilities
import ability_participant_registry
import ability_persistence
import ability_variants
import ability_voice_rules
import combat_counter_reactions
import combat_hold
import combat_spell_heal
import condition_produce
import condition_voice_rules
import conditions
import db
import db_mutations
import db_mutations_conditions
import db_queries
import dice
import event_types as E
import hp_changed_payload
import infusion
import patron_synergy_heal
import reaction_gate
import reaction_spend
import spells
from combat_ability_gate import (
    MARSHAL_RALLY,
    RALLYING_SHOUT,
    SHADOW_STEP,
    SHIELD_BASH,
    attack_recipe,
    combat_ability,
    require_rally_target,
)
from combat_ability_save import requires_hostile_target
from combat_events import isolated_publish
from game_events import publish_game_event
from resource_costs import gate_pool
from session_data import AuthenticatedActor, SessionData
from song_of_rest import SONG_OF_REST
from tool_support import _validate_id

logger = logging.getLogger("divineruin.tools")


async def _request_ability_activation_impl(
    context: RunContext[SessionData],
    ability_id: str,
    *,
    variant_id: str | None = None,
    target_id: str | None = None,
    target_ids: list[str] | None = None,
    destination: dict | None = None,
    db_mod=db,
    queries_mod=db_queries,
    persistence_mod=ability_persistence,
    abilities_mod=abilities,
    variants_mod=ability_variants,
    conditions_mod=conditions,
    conditions_mutations_mod=db_mutations_conditions,
    condition_produce_mod=condition_produce,
) -> str:
    _validate_id(ability_id, "ability_id")
    base_id = patron_synergy_heal.INSPIRE if ability_id == patron_synergy_heal.INSPIRE_HEAL else ability_id
    try:
        ability = abilities_mod.get_ability(base_id)
    except ValueError as e:
        raise ToolError(str(e)) from e

    session: SessionData = context.userdata
    if runtime := ability_participant_registry.runtime_for_action(ability.id):
        raise ToolError(runtime.activation_refusal(session.in_combat))
    if ability.id == MARSHAL_RALLY and not session.in_combat:
        raise ToolError(f"Rally can only be used in combat. To use it, declare {ability.id} in a combat phase.")
    reaction_actor = session.require_reaction_actor() if ability.ability_type == "reaction" else None
    player_id = reaction_actor.player_id if reaction_actor is not None else session.acting_player_id

    async def activate_unlocked(prepared_spend=None) -> str:
        if session.in_combat and ability.ability_type != "reaction":
            if recipe := attack_recipe(ability.id):
                if "quick_fingers_mode" in recipe:
                    raise ToolError(
                        'Declare a melee attack with rider="quick_fingers" and quick_fingers_mode steal, plant or swap. '
                        'For plant or swap, use quick_fingers_item from query_info(kind="inventory").'
                    )
                if "riders" in recipe:
                    riders = " or ".join(f'rider="{rider}"' for rider in recipe["riders"])
                    raise ToolError(f"Declare a weapon attack with {riders}.")
                weapon = "melee weapon" if ability.id == SHIELD_BASH else "weapon"
                raise ToolError(f'Declare an attack with the equipped {weapon} and rider="{recipe["rider"]}".')
            if not combat_ability(ability):
                raise ToolError(f"{ability.name} has no combat action — it cannot be used in a fight.")
            declared_id = ability.spell_id or variant_id or ability_id
            if ability.id == SHADOW_STEP:
                raise ToolError(
                    f"{ability.name} cannot be activated in combat — declare {declared_id} in the combat phase "
                    "with kind=ability_move and a destination {x,y,z} in feet."
                )
            raise ToolError(
                f"{ability.name} cannot be activated in combat — declare {declared_id} in the combat phase."
            )
        return await _request_ability_activation_unlocked(
            context,
            ability_id,
            variant_id=variant_id,
            target_id=target_id,
            target_ids=target_ids,
            db_mod=db_mod,
            queries_mod=queries_mod,
            persistence_mod=persistence_mod,
            abilities_mod=abilities_mod,
            variants_mod=variants_mod,
            conditions_mod=conditions_mod,
            conditions_mutations_mod=conditions_mutations_mod,
            condition_produce_mod=condition_produce_mod,
            player_id=player_id,
            reaction_actor=reaction_actor,
            prepared_spend=prepared_spend,
        )

    if ability.id == infusion.ABILITY_ID:
        async with session.combat_state_lock:
            return await activate_unlocked()
    if ability.ability_type != "reaction":
        return await activate_unlocked()

    # OUT OF COMBAT the reaction gate does not apply (lead decision, 2026-09-01). Four shipped
    # reactions fire outside a fight by their own effect text -- spy_plausible_deniability
    # ("when accused/confronted"), diplomat_objection ("when an NPC is about to act against your
    # wishes") -- and gating them on a combat beat DELETED that behaviour. There is no reaction
    # budget outside combat, so ungated here is the pre-story status quo, not a new hole.
    if session.combat_state is None:
        return await activate_unlocked()

    async with session.combat_state_lock:
        state = session.combat_state
        try:
            reaction_gate.validate_reaction_activation(state, player_id, ability_id)
            spend = combat_hold.preflight_spend(state, player_id, ability_id)
            if ability_id == reaction_spend.SIDESTEP:
                actor = state.get_participant(player_id)
                assert actor is not None
                step = combat_counter_reactions.sidestep_declaration(state, actor, destination)
                spend["destination"] = step.destination
        except ValueError as e:
            raise ToolError(str(e)) from e

        result = await activate_unlocked(spend)
        # The live state, not `state`: a reference taken before an await cannot see a replacement made
        # during it. combat_state_lock orders this process's writers; it is not a substitute for that rule.
        combat_hold.record_spend(session.combat_state, player_id, spend)
        return result


async def _request_ability_activation_unlocked(
    context: RunContext[SessionData],
    ability_id: str,
    *,
    variant_id: str | None = None,
    target_id: str | None = None,
    target_ids: list[str] | None = None,
    db_mod=db,
    queries_mod=db_queries,
    persistence_mod=ability_persistence,
    abilities_mod=abilities,
    variants_mod=ability_variants,
    conditions_mod=conditions,
    conditions_mutations_mod=db_mutations_conditions,
    condition_produce_mod=condition_produce,
    player_id: str | None = None,
    reaction_actor: AuthenticatedActor | None = None,
    prepared_spend: dict | None = None,
) -> str:
    context.disallow_interruptions()
    _validate_id(ability_id, "ability_id")
    if variant_id is not None:
        _validate_id(variant_id, "variant_id")
    if target_id is not None:
        _validate_id(target_id, "target_id")
    for tid in target_ids or []:
        _validate_id(tid, "target_id")
    session: SessionData = context.userdata
    player_id = session.acting_player_id if player_id is None else player_id
    logger.info("request_ability_activation called: ability=%s player=%s", ability_id, player_id)
    heal_mode = ability_id == patron_synergy_heal.INSPIRE_HEAL
    if heal_mode:
        ability_id = patron_synergy_heal.INSPIRE

    try:
        ability = abilities_mod.get_ability(ability_id)
    except ValueError as e:
        raise ToolError(str(e)) from e

    if ability.id == SONG_OF_REST:
        raise ToolError('Use Song of Rest with rest(rest_type="short", use_song_of_rest=true).')

    if requires_hostile_target(ability):
        raise ToolError(f"{ability.name} needs a foe — use it in a fight.")

    # Multi-target cap (M4.8 story-017): normalize + validate a party-wide ability target list through
    # the SAME normalize_target_list SSOT the spell + in-combat-ability paths use (rejects both-args /
    # over-cap / empty / a single-target ability mass-targeted). BEFORE any resource write.
    if target_ids is not None:
        try:
            target_ids = spells.normalize_target_list(ability, target_id, target_ids)
        except ValueError as e:
            raise ToolError(str(e)) from e

    infusion_result = None
    condition_applied: str | None = None  # the produced condition, surfaced on the response post-commit
    condition_targets: list[str] | None = None  # multi-target voiced allies (M4.8 story-017)

    # Deterministic cross-player lock order (M14 story-008, debt 361417d1bea5), via the shared
    # deadlock-safe helper (story-005): pre-lock the caster + any OOC condition-producing targets in
    # ONE ascending-player_id batch — an in-combat call, or a self / companion / no-target activation,
    # locks just the caster.
    heal_packet: dict = {}
    delivery_policy = ability_voice_rules.policy(ability_id)
    produces_ooc = not session.in_combat and (
        ability.applies_condition is not None
        or delivery_policy in (ability_voice_rules.DeliveryPolicy.BOTH, ability_voice_rules.DeliveryPolicy.HEARING)
    )
    async with db_mod.transaction() as conn:
        locked_rows, player = await condition_produce_mod.lock_ooc_caster_and_targets(
            produces_ooc=produces_ooc,
            player_id=player_id,
            target_id=target_id,
            target_ids=target_ids,
            party_member_ids=session.party.member_ids,
            queries_mod=queries_mod,
            conn=conn,
        )
        if prepared_spend is not None and ability_id in reaction_spend.COUNTERS:
            assert session.combat_state is not None
            try:
                await combat_counter_reactions.prepare_equipment(
                    session.combat_state, player_id, player, prepared_spend, queries=queries_mod, conn=conn
                )
            except ValueError as error:
                raise ToolError(str(error)) from error
        if heal_mode:
            try:
                patron_synergy_heal.require_inspire_heal(player)
            except ValueError as e:
                raise ToolError(str(e)) from e
        # Own-the-base gate (story-006): reject an ability the player hasn't learned
        # BEFORE any resource deduction. Core/reaction are always-known for the
        # archetype; an elective needs a character_abilities row (queried only then).
        owned_elective = (
            await persistence_mod.owns_elective(player_id, ability_id, conn=conn)
            if ability.ability_type == "elective"
            else False
        )
        if not abilities_mod.owns_ability(player.get("class"), player["level"], ability, owns_elective=owned_elective):
            raise ToolError(f"You haven't learned {ability.name}.")

        variant = None
        if variant_id is not None:
            active_variant_id = await persistence_mod.get_active_variant(player_id, ability_id, conn=conn)
            if active_variant_id != variant_id:
                member_name = player.get("name") or player_id
                raise ToolError(f"{member_name} does not have {variant_id} active for {ability.name}.")
            try:
                variant = variants_mod.get_variant(ability_id, variant_id)
            except ValueError as e:
                raise ToolError(str(e)) from e
        if ability.applies_condition == "inspired":
            try:
                eligible = condition_voice_rules.spoken_buff_targets(
                    "inspired",
                    session.combat_state,
                    player_id,
                    target_ids or [target_id or player_id],
                    rows=locked_rows,
                )
            except ValueError as e:
                raise ToolError(str(e)) from e
            if target_ids is not None:
                target_ids = eligible
            else:
                target_id = eligible[0]
        recipients = target_ids or [target_id or player_id]
        if produces_ooc:
            missing = [tid for tid in recipients if tid in session.party.member_ids and tid not in locked_rows]
            if missing:
                raise ToolError(f"Communication party recipients not found: {missing}")
        if session.combat_state is not None and ability.ability_type == "reaction":
            recipients = []
            if delivery_policy in (ability_voice_rules.DeliveryPolicy.BOTH, ability_voice_rules.DeliveryPolicy.HEARING):
                recipients = [ability_voice_rules.reaction_recipient(ability_id, session.combat_state.open_window)]
        try:
            ability_voice_rules.require_ability_delivery(
                ability_id, session.combat_state, player_id, recipients, rows=locked_rows
            )
        except ValueError as e:
            raise ToolError(str(e)) from e
        if ability.id == RALLYING_SHOUT and not session.in_combat:
            eligible = {
                pid
                for pid, row in locked_rows.items()
                if row["location_id"] == player["location_id"] and row.get("hp", {}).get("current", 0) > 0
            }
            if session.companion_can_act and session.companion is not None:
                eligible.add(session.companion.id)
            try:
                require_rally_target(player_id, target_id, eligible)
            except ValueError as e:
                raise ToolError(str(e)) from e
        prepared_infusion = await infusion.prepare(player, conn=conn) if ability.id == infusion.ABILITY_ID else None
        if heal_mode:
            profile = patron_synergy_heal.inspire_heal()
            try:
                heal_rows = combat_spell_heal.exploration_recipients(
                    ability, profile, player_id, player, target_id, target_ids, locked_rows
                )
            except ValueError as e:
                raise ToolError(str(e)) from e
        cost = variant.cost if variant is not None else ability.cost

        # Gate Stamina then Focus (fail-loud, pure); each returns the post-deduct
        # value or None when its cost is 0. One write below applies both.
        new_stamina = gate_pool(player, "stamina", cost.stamina, label=ability.name)
        new_focus = gate_pool(player, "focus", cost.focus, label=ability.name)
        # Revalidate the captured generation inside the tx that owns the debit: the row lock and
        # the variant lookup above are awaits, and the speaker's connection can be revoked across
        # them. The BINDING cannot change under this task, so re-reading it proves nothing — the
        # validator call is the check, and it raises on a generation that is no longer live.
        if new_stamina is not None or new_focus is not None:
            session.validate_acting_player(player_id)
            await persistence_mod.update_player_resources(player_id, stamina=new_stamina, focus=new_focus, conn=conn)

        if prepared_infusion is not None:
            infusions, infusion_result = prepared_infusion
            await infusion.save(player_id, infusions, conn=conn)

        if prepared_spend is not None:
            if not session.combat_state_lock.locked():
                raise RuntimeError("reaction checkpoint requires combat_state_lock")
            if session.combat_state is None:
                raise ValueError("reaction combat disappeared before checkpoint")
            persisted_state = copy.deepcopy(session.combat_state)
            combat_hold.record_spend(persisted_state, player_id, prepared_spend)
            await db_mutations.save_combat_state(persisted_state.combat_id, persisted_state.to_dict(), conn=conn)

        if heal_mode:
            session.validate_acting_player(player_id)
            results = await combat_spell_heal.land_exploration(
                profile,
                player,
                heal_rows,
                caster_id=player_id,
                synergy=None,
                packet=heal_packet,
                conn=conn,
                dice_mod=dice,
            )
            combat_spell_heal.inspire_receipt(heal_packet, profile, results)
        elif ability.applies_condition is not None and not session.in_combat:
            try:
                session.validate_acting_player(player_id)
                voiced = await condition_produce_mod.produce_ooc_condition(
                    ability.applies_condition,
                    ability_id,
                    target_id=None if target_ids else target_id,
                    target_ids=target_ids,
                    caster_row=player,
                    caster_id=player_id,
                    party_member_ids=session.party.member_ids,
                    companion_id=(session.companion.id if session.companion and session.companion.is_present else None),
                    queries_mod=queries_mod,
                    conditions_mod=conditions_mod,
                    conditions_mutations_mod=conditions_mutations_mod,
                    locked_rows=locked_rows,
                    conn=conn,
                )
            except ValueError as e:
                raise ToolError(str(e)) from e
            if voiced:
                condition_applied = ability.applies_condition
                # Surface the per-ally voiced set only on the multi-target path (audio-first
                # attribution), mirroring the spell producer; single/self keep just condition_applied.
                if target_ids:
                    condition_targets = voiced

    response = {
        "narration_cue": variant.narration_cue if variant is not None else ability.narration_cue,
        "effect": variant.effect if variant is not None else ability.effect,
        "deducted": {"stamina": cost.stamina, "focus": cost.focus},
        "variable_cost": cost.scaling,
        **heal_packet,
    }
    if infusion_result is not None:
        response["infusion"] = infusion_result
    if heal_mode:
        for pid, hp in combat_spell_heal.hp_updates(player_id, heal_packet).items():
            recipient = player if pid == player_id else heal_rows[pid]
            health = hp_changed_payload.from_player(recipient, current=hp["hp_current"])
            with isolated_publish("Inspire healing HP"):
                await publish_game_event(
                    session.room, E.HP_CHANGED, health, event_bus=session.event_bus, destination_identities=[pid]
                )
    # Cultural attribution exists only for the mentor-taught form.
    if variant is not None:
        response["cultural_attribution"] = variant.cultural_attribution
    # Producer narration signal (M4.8 story-005) — set only when the condition actually landed
    # (or a non-player narrate-only target); the apply/persist happened inside the tx above.
    if condition_applied is not None:
        response["condition_applied"] = condition_applied
    if condition_targets is not None:
        response["condition_targets"] = condition_targets
    return json.dumps(response)
