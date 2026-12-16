"""Resolve-phase transactions and post-commit session updates."""

import copy
import json
import logging
from dataclasses import replace
from typing import Any

from livekit.agents.llm import ToolError
from livekit.agents.voice import RunContext

import ability_combat_registry
import ability_participant_registry
import character_spells
import check_resolution_attack
import check_resolution_save
import combat_ally_pass
import combat_hold
import combat_hollow_resonance
import combat_phase
import combat_spatial
import combat_spatial_declarations
import combat_turn_flight
import combat_wrap
import combat_wrongdoing
import concentration_break
import db
import db_mutations
import db_mutations_resonance
import db_queries
import db_quest_queries
import db_relationship_queries
import encounter_registry
import enemy_pockets
import event_types as E
import item_heal
import oath_timed
import resonance_events
import roll_interventions
import scene_encounter_registry
import spell_casting
import veil_ward_events
import ward_resolution
from combat_ability import AbilityCastOutcome
from combat_departure import departed_target
from combat_down import sync_companion_consciousness
from combat_end import _end_combat_finish
from combat_events import EventSink, emit_or_publish, isolated_publish
from combat_fate_rolls import PhaseRolls
from combat_packet import _prevalidate_ability_focus, _resolve_one_packet
from combat_phase_recovery import PrevalidationRefusal, phase_transaction_with_recovery
from combat_state import CombatState
from combat_support import _participant_roster, _require_combat
from combat_ui_update import build_combat_ui_update
from declarations import DeclarationType
from session_data import SessionData

logger = logging.getLogger("divineruin.tools")


async def _resolve_phase_locked(
    context: RunContext[SessionData] | SessionData,
    *,
    mutations=db_mutations,
    queries=db_queries,
    quest_queries=db_quest_queries,
    relationship_queries=db_relationship_queries,
    resolver=check_resolution_attack,
    save_resolver=check_resolution_save,
    concentration_break_mod=concentration_break,
    resonance_mutations=db_mutations_resonance,
    resonance_events_mod=resonance_events,
    db_mod=db,
    cast_resolver=spell_casting,
    character_spells_mod=character_spells,
    kept: check_resolution_attack.D20CheckCore | None = None,
    resuming: bool = False,
    legendary_start: CombatState | None = None,
) -> str | tuple:
    logger.info("resolve_phase called")
    session = context if isinstance(context, SessionData) else context.userdata

    cs = legendary_start if legendary_start is not None else _require_combat(session)
    legendary = cs.legendary_continuation
    if ability_combat_registry.continuation_pending(cs):
        return json.dumps(
            await ability_combat_registry.resume_continuation(
                session,
                cs,
                db_mod=db_mod,
                queries=queries,
                mutations=mutations,
                concentration_break_mod=concentration_break_mod,
                kept=kept,
            )
        )
    if legendary is None and cs.beat not in (combat_phase.PhaseBeat.RESOLUTION, combat_phase.PhaseBeat.NARRATION):
        raise ToolError(f"Not at the resolution or narration beat (current beat: {cs.beat}). Call declare_phase first.")
    try:
        if legendary is None:
            combat_spatial_declarations.preflight_state(cs)
    except ValueError as error:
        raise ToolError(str(error)) from error
    resolving_allies = cs.beat == combat_phase.PhaseBeat.RESOLUTION

    # Ally results commit before held actions; only the drained held pass wraps the phase.
    pending_by_member: dict[str, int] = {}
    shadow_veils: list[dict] = []
    end_data: dict | None = None
    # Capture before recovery can restore state, so rollback cannot imply ward expiry.
    ward_before = cs.veil_ward
    # Client events must remain buffered until the transaction commits.
    sink = EventSink()
    packet_deps: dict[str, Any] = {
        "mutations": mutations,
        "queries": queries,
        "resolver": resolver,
        "concentration_break_mod": concentration_break_mod,
        "cast_resolver": cast_resolver,
    }
    fate_rolls = PhaseRolls(kept=kept)
    cast_outcome = AbilityCastOutcome()
    packet_summaries: list[dict] = []
    previous_judgments = len(cs.judgment_rewards)
    async with phase_transaction_with_recovery(session, cs, db_mod=db_mod, mutations=mutations) as conn:
        oath_before = await oath_timed.snapshot(conn, cs, session)
        adv = None
        if resolving_allies and cs.ally_continuation is None:
            # Reopen declaration on malformed persisted actions instead of retrying them forever.
            try:
                state, adv = combat_phase.advance_combat_phase(cs)
                combat_spatial_declarations.preflight(state, [(p.actor_id, p.declaration) for p in adv.packets])
            except ValueError as e:
                raise PrevalidationRefusal(ToolError(str(e))) from e
        else:
            state = copy.deepcopy(cs)
        await enemy_pockets.initialize(state, conn=conn, queries=queries)

        if resolving_allies:
            if adv is not None:
                # Defend protects the whole phase, including attacks earlier in initiative.
                for packet in adv.packets:
                    if packet.declaration.type is not DeclarationType.DEFEND or not packet.declaration.ac_bonus:
                        continue
                    defender = state.get_participant(packet.actor_id)
                    if (
                        defender is not None
                        and not defender.is_fallen
                        and combat_turn_flight.flight_condition(defender) is None
                    ):
                        state.ac_modifiers[packet.actor_id] = packet.declaration.ac_bonus

                # Refuse unaffordable abilities before any actor writes HP; recovery reopens declaration.
                try:
                    active = [p for p in adv.packets if departed_target(state, p.declaration) is None]
                    players_by_id = await _prevalidate_ability_focus(
                        session,
                        state,
                        replace(adv, packets=active),
                        conn=conn,
                        queries=queries,
                        cast_resolver=cast_resolver,
                        character_spells_mod=character_spells_mod,
                    )
                    await item_heal.preflight(
                        session,
                        state,
                        ((p.actor_id, p.declaration) for p in active),
                        conn=conn,
                        queries=queries,
                    )
                except ToolError as error:
                    raise PrevalidationRefusal(error) from error

                ally_packets, enemy_packets = combat_phase.partition_packets(state, adv.packets)
                cursor = combat_ally_pass.begin_ally_pass(state, ally_packets, enemy_packets, players_by_id)
            else:
                cursor = state.ally_continuation
                assert cursor is not None
                players_by_id = await combat_ally_pass.lock_remaining_players(cursor, queries, conn)

            packet_summaries = await combat_ally_pass.run_ally_pass(
                session,
                state,
                cursor,
                players_by_id,
                fate_rolls=fate_rolls,
                resolve_packet=_resolve_one_packet,
                packet_deps={**packet_deps, "conn": conn, "sink": sink, "cast_outcome": cast_outcome},
            )
        else:
            packet_summaries = await combat_hold.pump(
                session,
                state,
                packet_deps={**packet_deps, "conn": conn, "sink": sink, "cast_outcome": cast_outcome},
                fate_rolls=fate_rolls,
                execution_id=legendary["execution_id"] if legendary is not None else None,
            )
            if legendary is not None and state.open_window is None and fate_rolls.pending is None:
                state.legendary_continuation = None

        ability_facts = ability_participant_registry.settlement_facts(packet_summaries)
        residue = await scene_encounter_registry.residue(
            session, state, queries=queries, mutations=mutations, conn=conn
        )
        # A held argument that ends combat must hand off before the incoming tool can run.
        ended_on_argument = state.deescalated and combat_ally_pass.held_argument(cs.ally_continuation) is not None
        if (
            legendary is None
            and (not resolving_allies or ended_on_argument)
            and state.open_window is None
            and fate_rolls.pending is None
        ):
            (
                state,
                wrap,
                wrap_adv,
                exhaustion_narration,
                ended_outcome,
                end_data,
                pending_by_member,
                shadow_veils,
            ) = await combat_wrap.wrap_phase(
                session,
                state,
                conn=conn,
                sink=sink,
                mutations=mutations,
                queries=queries,
                quest_queries=quest_queries,
                relationship_queries=relationship_queries,
                save_resolver=save_resolver,
                resonance_mutations=resonance_mutations,
                ability_facts=ability_facts,
                fate_rolls=fate_rolls,
            )

        if (
            legendary is not None
            or (resolving_allies and not ended_on_argument)
            or state.open_window is not None
            or fate_rolls.pending is not None
        ):
            exhaustion_narration: dict[str, str] = {}
            wrap = None
            wrap_adv = combat_phase.PhaseAdvance(
                beat_completed=combat_phase.PhaseBeat.NARRATION,
                legendary_available=[action for action in combat_phase._boss_legendaries(state) if "actions" in action]
                if state.beat == combat_phase.PhaseBeat.NARRATION
                and state.open_window is None
                and fate_rolls.pending is None
                else [],
            )
            ended_outcome = None
            pending_by_member = combat_hollow_resonance.take_totals(state)
            await emit_or_publish(
                sink,
                session.room,
                E.COMBAT_UI_UPDATE,
                build_combat_ui_update(state, ability_facts=ability_facts),
                event_bus=session.event_bus,
            )
            await mutations.save_combat_state(state.combat_id, state.to_dict(), conn=conn)
        oath_changes = await oath_timed.changes(conn, cs, session, oath_before)
        if end_data is not None and oath_changes:
            end_data["oath_changes"] = oath_changes
        assert fate_rolls.kept is None, "Selected Fate roll was not consumed"
        scene_facts = (
            await encounter_registry.read_scene_facts(state, queries=queries, conn=conn)
            if ended_outcome is None
            else {}
        )

    # Sync and tear down before fallible publishes, preventing a second reward payout.
    # Capture the combat location before teardown can move the party to its death anchor.
    ward_location_id = session.location_id
    handoff: tuple | None = None
    judgment_rewards = state.judgment_rewards[previous_judgments:]
    if resuming:
        roll_interventions.effects_committed(session)
    if ended_outcome is None:
        sync_companion_consciousness(session, state)
        session.combat_state = state
    else:
        assert end_data is not None
        end_data["judgment_rewards"] = judgment_rewards
        if residue:
            end_data["scene_residue"] = residue
        handoff = _end_combat_finish(session, state, ended_outcome, end_data)
    offer = None
    if fate_rolls.pending is not None:
        combat_id = state.combat_id

        async def resume(selected):
            async with session.combat_state_lock:
                current = session.combat_state
                if current is None or current.combat_id != combat_id:
                    return roll_interventions.cancel(session, "The original encounter is no longer active.")
                packet = await _resolve_phase_locked(
                    session,
                    mutations=mutations,
                    queries=queries,
                    quest_queries=quest_queries,
                    relationship_queries=relationship_queries,
                    resolver=resolver,
                    save_resolver=save_resolver,
                    concentration_break_mod=concentration_break_mod,
                    resonance_mutations=resonance_mutations,
                    resonance_events_mod=resonance_events_mod,
                    db_mod=db_mod,
                    cast_resolver=cast_resolver,
                    character_spells_mod=character_spells_mod,
                    kept=selected,
                    resuming=True,
                )
                if isinstance(packet, tuple):
                    return roll_interventions.Resumed(json.loads(packet[1]), handoff=packet)
                return roll_interventions.Resumed(
                    json.loads(packet),
                    paused=session.fate_offer is not None
                    or (session.combat_state is not None and session.combat_state.open_window is not None),
                )

        offer = fate_rolls.pending.offer(resume)
        session.fate_offer = offer
    for m in session.party.members:
        if m.player_id in pending_by_member:
            m.resonance.current = pending_by_member[m.player_id]

    for caster_id, cr in cast_outcome.results.items():
        if cr.unbound_veil_mastery_spent:
            session.member_state(caster_id).unbound_veil_mastery_used = True

    # Isolate each publish: a failed mirror must not block handoff or another member's update.
    if end_data is not None:
        from attribute_increase_events import publish_snapshots

        with isolated_publish("resolve_phase level snapshots"):
            await publish_snapshots(session, end_data["level_up_recipients"])
    with isolated_publish("resolve_phase sink flush"):
        await sink.flush()

    with isolated_publish("resolve_phase ward push"):
        # Ending-combat ward publication covers surviving wards; this covers expired wards.
        if ward_before is not None and state.veil_ward is None:
            expired_ward, expired_scope = await ward_resolution.resolve_scope_ward_with_scope(
                session, conn=await db_mod.get_pool(), location_id=ward_location_id
            )
            await veil_ward_events.publish_veil_ward_changed(session, expired_ward, expired_scope)

    for caster_id, cr in cast_outcome.results.items():
        with isolated_publish(f"resolve_phase deferred cast events ({caster_id})"):
            await cr.flush_events()

    for m in session.party.members:
        if m.player_id in pending_by_member:
            with isolated_publish(f"resolve_phase resonance push ({m.player_id})"):
                await resonance_events_mod.publish_resonance_changed(
                    session, resonance_track=m.resonance, caster_id=m.player_id
                )

    effects = wrap.ability_effects if wrap is not None else {}
    if state.wrap_continuation is not None:
        effects = state.wrap_continuation["wrap"].get("ability_effects", {})

    if handoff is not None:
        if terminal_effects := ability_combat_registry.facts(state, effects, terminal=True):
            agent, payload = handoff
            handoff = agent, json.dumps({**json.loads(payload), "ability_effects": terminal_effects})
        logger.info("resolve_phase: engine end-condition %s -> end_combat", ended_outcome)
        return handoff

    response = {
        **scene_facts,
        **encounter_registry.combat_facts(state),
        "spatial": combat_spatial.response_facts(state, session.acting_player_id, session.primary_player_id),
        "beat": state.beat,
        "round": state.round_number,
        "packets": packet_summaries,
        **({"oath_changes": oath_changes} if oath_changes else {}),
        "participants": _participant_roster(state.participants),
        "next": (
            {"phase": state.beat, "verbs": ["activate"], "waiting_on": None}
            if offer is not None
            else combat_wrap.next_envelope(state)
        ),
        "death_saves_due": wrap.death_saves_due if wrap else [],
        **({"concentration_expired": wrap.concentration_expired} if wrap and wrap.concentration_expired else {}),
        **({"rally_saves": wrap.rally_saves} if wrap and wrap.rally_saves else {}),
        **({"oath_saves": wrap.oath_saves} if wrap and wrap.oath_saves else {}),
        "threshold_walk_returns": wrap.threshold_walk_returns if wrap else [],
        "exhaustion_narration": exhaustion_narration,
        "legendary_available": wrap_adv.legendary_available,
    }
    if ability_effects := ability_combat_registry.facts(state, effects):
        response["ability_effects"] = ability_effects
    if legendary is not None:
        response.update(
            actor_id=legendary["actor_id"],
            action_id=legendary["action_id"],
            legendary_actions_remaining=legendary["remaining"],
        )
    if residue:
        response["scene_residue"] = residue
    if shadow_veils:
        response["shadow_veils"] = shadow_veils
    if judgment_rewards:
        response["judgment_rewards"] = judgment_rewards
    if offer is not None:
        response.update(offer.response())
    if facts := combat_wrongdoing.aggression_facts(state):
        response["wrongdoing"] = facts
    logger.info(
        "resolve_phase result: beat=%s, round=%d, packets=%d", state.beat, state.round_number, len(packet_summaries)
    )
    return json.dumps(response)
