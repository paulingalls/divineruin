"""Combat teardown — end_combat tool."""

import logging
import random
from copy import deepcopy

from livekit.agents.llm import ToolError, function_tool
from livekit.agents.voice import RunContext

import ability_participant_registry
import combat_end_finish
import combat_regeneration
import combat_resolution
import combat_rewards
import concentration_lifetime
import db
import db_content_queries
import db_mutations
import db_mutations_reputation
import db_mutations_veil_ward
import db_queries
import db_quest_queries
import db_relationship_queries
import encounter_registry
import enemy_pockets
import event_triggers
import event_types as E
import oath_timed
import patron_deeds
import play_events
import play_fights
import pricing_queries
import quest_progress
from combat_conditions_persist import reconcile_member_conditions
from combat_durability import _accrue_durability, _find_equipped
from combat_end_lives import settle_lives
from combat_events import EventSink, emit_or_publish, isolated_publish
from combat_handoff import build_handoff_agent as _build_handoff_agent
from combat_sound_content import COMBAT_SOUND_EXPORTS
from combat_sound_events import publish_combat_sounds as _publish_sounds
from combat_support import _require_combat
from db_errors import db_tool
from inventory_refresh import inventory_payload
from reputation import reputation_shift
from session_data import CombatState, SessionData
from veil_ward import WardScope
from veil_ward_events import veil_ward_payload

logger = logging.getLogger("divineruin.tools")

_VALID_OUTCOMES = ("victory", "defeat", "fled")
_STINGER_SOUND = {
    "victory": "SOUND_COMBAT_VICTORY",
    "defeat": "SOUND_COMBAT_DEFEAT",
    "fled": "SOUND_COMBAT_FLED",
    # A Diplomat talked the enemies down (M4.6a story-004): a non-violent end, closest to a
    # withdrawal — reuse the fled stinger. No loot/resurrection (those gate on victory/defeat).
    "deescalated": "SOUND_COMBAT_FLED",
}


@function_tool()
@db_tool
async def end_combat(
    context: RunContext[SessionData],
    outcome: str,
) -> str | tuple:
    """End the current combat. Outcome must be 'victory', 'defeat', or 'fled'.
    On victory, XP and loot from the defeated enemies are granted automatically —
    narrate the returned xp_granted, any milestone_grants, and the specialization
    fork if one opened. Clears all combat state."""
    return await _end_combat_impl(context, outcome)


async def _end_combat_impl(context: RunContext[SessionData], outcome: str, **di) -> str | tuple:
    """Serialise the end against the other path that can end this fight (resolve_phase's WRAP).

    `combat_state` is the only re-entry guard and cannot be released until the transaction commits
    (an earlier release would let a retried end pay the party twice), so two overlapping ends would
    both pass `_require_combat` and both run grant_victory_rewards — the encounter paid out twice,
    level-ups and milestone grants included. Under the lock the waiter re-reads `combat_state` after
    the holder cleared it and raises "Not in combat". See SessionData.combat_state_lock.
    """
    session: SessionData = context.userdata
    async with session.combat_state_lock:
        return await _end_combat_locked(context, outcome, **di)


async def _end_combat_locked(
    context: RunContext[SessionData],
    outcome: str,
    *,
    mutations=db_mutations,
    queries=db_queries,
    quest_queries=db_quest_queries,
    relationship_queries=db_relationship_queries,
    db_mod=db,
) -> str | tuple:
    """Standalone end_combat tool entry: validate, run the DB writes in their OWN transaction, apply
    the in-memory teardown + agent handoff the instant it commits, then flush the buffered events.

    The resolve_phase path does NOT call this — it shares its phase transaction by invoking
    _end_combat_db (in-tx) and _end_combat_finish (post-commit) directly (story-005, Seam 1)."""
    logger.info("end_combat called: outcome=%s", outcome)
    session: SessionData = context.userdata
    cs = _require_combat(session)

    # A round is TWO commits (M29, story-016), and combat_state_lock cannot cover the GAP between
    # them: after the ally commit the enemy actions sit persisted as pending, and ending here would
    # pay the party and delete the combat row with an enemy's turn still queued. Refuse loud and
    # name the next action rather than force-end into a silent data loss (constraint 4). The cost,
    # on the record: end_combat("fled") is unavailable for one beat.
    if cs.continuation_held():
        raise ToolError("A combat roll is still held. Call resolve_phase before ending combat.")
    if cs.held_actions:
        raise ToolError(
            f"{len(cs.held_actions)} enemy action(s) are still held pending at the narration beat — "
            "call resolve_phase to close the beat, then end combat."
        )

    if outcome.lower() not in _VALID_OUTCOMES:
        raise ToolError(f"Invalid outcome. Must be one of: {_VALID_OUTCOMES}")
    outcome = outcome.lower()

    cs = deepcopy(cs)
    sink = EventSink()
    async with db_mod.transaction() as conn:
        await play_fights.lock_session(conn, session.lifetime)
        oath_before = await oath_timed.snapshot(conn, cs, session)
        end_data = await _end_combat_db(
            session,
            cs,
            outcome,
            mutations=mutations,
            queries=queries,
            quest_queries=quest_queries,
            relationship_queries=relationship_queries,
            conn=conn,
            sink=sink,
        )
        end_data["oath_changes"] = await oath_timed.changes(conn, cs, session, oath_before)
    # The COMMIT is what makes the party's XP/loot/coin durable, so the guard against a second end
    # (session.combat_state, which _require_combat reads) must be released with it — story-010.
    # Anything fallible left between the commit and the teardown is a window where the rewards are
    # banked but a retried end_combat would pay the whole party AGAIN. On rollback the exception
    # propagates out of the `async with` and skips this, so combat_state survives and the end stays
    # retryable. _end_combat_finish does no awaits, no DB and no events, so hoisting it above the
    # flush costs nothing; its one fallible step (building the handoff agent) is isolated and
    # fallback-guarded in _build_handoff_agent so it cannot strand the session either.
    result = _end_combat_finish(session, cs, outcome, end_data)
    from attribute_increase_events import publish_snapshots

    with isolated_publish("end_combat snapshots"):
        await publish_snapshots(session, end_data["level_up_recipients"])
    with isolated_publish("end_combat"):
        await sink.flush()
    return result


@play_events.session_operation
async def _end_combat_db(
    session: SessionData,
    cs: CombatState,
    outcome: str,
    *,
    mutations,
    queries,
    quest_queries=db_quest_queries,
    relationship_queries=db_relationship_queries,
    conn,
    sink: EventSink,
    ability_facts: dict | None = None,
    content=db_content_queries,
    pricing=pricing_queries,
    reputation_mutations=db_mutations_reputation,
    ward_mutations_mod=db_mutations_veil_ward,
    rng: random.Random | None = None,
) -> dict:
    """The DB-mutating + event-emitting half of end_combat, run INSIDE a transaction (the phase
    tx when invoked from resolve_phase, or end_combat's own). Accrues weapon durability, grants
    role-scaled loot + currency on victory, deletes the combat row, and buffers COMBAT_ENDED + the
    stinger into ``sink`` (released post-commit). Touches NO in-memory session state — that is
    _end_combat_finish's job, deferred to post-commit so a rollback leaves the session pristine.
    Returns the data finish needs to build the response.

    ``rng`` seeds the currency rolls (a fresh system Random by default)."""
    import concealment

    fight_members = play_fights.member_facts(cs.participants) if session.lifetime is not None else []
    await enemy_pockets.initialize(cs, conn=conn, queries=queries, content=content)
    cs.order_riders.clear()
    await encounter_registry.end(
        session, cs, outcome, "before_settlement", mutations=mutations, queries=queries, conn=conn
    )

    quest_updates = await quest_progress.advance_on_combat_end(
        session,
        cs,
        outcome,
        conn=conn,
        sink=sink,
        queries=queries,
        quest_queries=quest_queries,
        relationship_queries=relationship_queries,
        mutations=mutations,
        content=content,
    )
    await encounter_registry.end(
        session, cs, outcome, "after_settlement", mutations=mutations, queries=queries, conn=conn
    )
    enemies = [p for p in cs.participants if p.type == "enemy"]
    combat_cleared = bool(enemies) and all(p.is_fallen for p in enemies)
    authored = event_triggers.PendingEvents()
    await event_triggers.settle(
        session,
        "fight_ended",
        cs.location_id,
        authored,
        conn=conn,
        encounter_id=cs.encounter_id,
        combat_outcome=outcome,
        combat_cleared=combat_cleared,
        content=content,
        queries=queries,
    )
    for event_type, payload in authored.events:
        await sink.emit(session.room, event_type, payload, event_bus=session.event_bus)
    rng = rng or random.Random()
    actor_id = session.acting_player_id
    primary_id = session.primary_player_id
    # Loot, coin and XP live in combat_rewards (decision dcc9c1cc1221). All of it runs in THIS
    # transaction and buffers into ``sink``, so a rolled-back phase un-grants every reward and drops
    # the unflushed events. XP is a Resolve now (M28 story-001), not a "call an award tool with
    # this total" note to the LLM — transactional with the fight that earned it, so it can't be
    # forgotten, doubled, or invented, and every player participant is paid, not just the primary.
    rewards = combat_rewards.VictoryRewards()
    if outcome == "victory":
        rewards = await combat_rewards.grant_victory_rewards(
            cs.participants,
            rng,
            recipient_id=actor_id,
            summary_player_id=primary_id,
            reason=f"Victory at {cs.location_id}",
            mutations=mutations,
            queries=queries,
            pricing=pricing,
            content=content,
            conn=conn,
            channel=combat_rewards.RewardChannel(sink, session.room, session.event_bus),
        )

    # Accrue per-encounter weapon durability (1 hit, 2 on a crit vs a heavily-armored target),
    # hollow-doubled. Reads each member's own weapon flags (set live during the loop); the flag
    # RESET is deferred to _end_combat_finish so a rolled-back phase keeps them set for the retry.
    # M18 story-003: EVERY player PARTICIPANT who swung accrues their OWN equipped weapon's
    # durability, keyed on their own corruption_level for the hollow-zone doubling. Iterates the
    # combat participants (uniform with the loot/currency/conditions/resurrection recipient sets),
    # so a mid-combat joiner is excluded. The speaker's result is surfaced in the response
    # (single-session handoff); other members' accrual lands in the DB.
    weapon_durability: dict = {}
    for p in cs.participants:
        if p.type != "player":
            continue
        # Durability needs the PartyMember (weapon_used lives there, unlike the other paths that key
        # on the participant id directly). Non-raising member() + skip: a player participant is a
        # party member in prod (combat_init), but skipping a stray one is a fail-safe for a
        # non-critical accrual rather than aborting the whole combat-end tx.
        member = session.party.member(p.id)
        if member is None or not member.weapon_used:
            continue
        inventory = await queries.get_player_inventory(member.player_id, conn=conn)
        weapon = _find_equipped(inventory, "weapon")
        if weapon is None:
            continue
        member_durability = await _accrue_durability(
            session,
            member.player_id,
            weapon,
            combat_resolution.weapon_hits_for_encounter(member.weapon_crit_vs_heavy),
            # The zone is the PARTY's, not the member's. corruption_level is location-derived and
            # never persisted; a joiner snapshots it once and movement only ever refreshes the
            # primary's. Reading the member's copy spared a joiner's weapon the doubled hollow-zone
            # wear their armor (which reads this same party value) correctly took.
            is_hollow_zone=combat_resolution.is_hollow_zone(session.corruption_level),
            conn=conn,
            sink=sink,
        )
        if member.player_id == actor_id:
            weapon_durability = member_durability

    regenerated = await combat_regeneration.settle(cs, conn=conn, mutations=mutations)
    concentration_updates, concentration_expired = await concentration_lifetime.settle_combat(
        session, cs, conn=conn, ended=True
    )

    # Persist cross-encounter conditions (M4.3, story-004; per-member M18 story-003): reconcile
    # EVERY player member's persistent conditions + surviving beneficial dice into their OWN
    # players.data row, not just the primary's — see reconcile_member_conditions. Same tx as the
    # row delete (atomic). Solo = one player participant, byte-identical to the single-player path.
    for player_part in cs.participants:
        if player_part.type != "player":
            continue
        await reconcile_member_conditions(player_part, conn=conn)

    await concealment.expire_combat(cs, conn=conn, queries=queries)
    ability_facts = ability_participant_registry.combat_end_facts(cs.participants, ability_facts or {})
    await oath_timed.settle(cs, conn=conn, reason="encounter_ended", round_number=cs.round_number, session=session)
    await mutations.delete_combat_state(cs.combat_id, conn=conn)

    # Deleting the combat row IS the encounter ward's expiry (scope_model.md §2), so the HUD must be
    # told — but with the RESOLVED state, not "the ward you had is gone" (§3). Only an encounter ward's
    # death can change wardedness here; an unwarded fight's end changes nothing and says nothing.
    #
    # Read the LOCATION scope explicitly rather than routing through resolve_scope_ward: this runs
    # INSIDE the tx, and session.combat_state is not cleared until _end_combat_finish (post-commit),
    # so the resolver would still see the ward we just deleted. Once the encounter scope is gone the only
    # scope that can still cover the party is the location — a Sacred site, or a pre-fight row. Same
    # shape as the dismiss path in veil_ward_tools.
    ward_light_synced = False
    resolved_location_ward: dict | None = None
    if cs.veil_ward is not None:
        location_scope = WardScope.location(session.location_id)
        location_ward = await ward_mutations_mod.read_active_ward(location_scope, conn=conn)
        # The session mirror is synced post-commit in _end_combat_finish (like combat_state), so a
        # rolled-back phase leaves session.location_ward pristine — this half touches no session
        # state. The EMITTED event may still be lost if the post-commit flush fails; the mirror is
        # the mirror, the committed delete is the truth (combat_events.POST_COMMIT_PUBLISH_FAILED).
        resolved_location_ward = location_ward
        ward_light_synced = True
        await sink.emit(
            session.room,
            E.VEIL_WARD_CHANGED,
            veil_ward_payload(location_ward, location_scope if location_ward is not None else None),
            event_bus=session.event_bus,
        )

    deed = {"fled": "fled_combat", "deescalated": "offered_mercy"}.get(outcome)
    if outcome == "victory" and combat_cleared:
        deed = "won_combat"
    if deed is not None:
        for player_id in sorted(p.id for p in cs.participants if p.type == "player"):
            await patron_deeds.record_deed(player_id, deed, conn=conn)
            if deed == "won_combat" and not session.ally_present_for(player_id):
                await patron_deeds.record_deed(player_id, "won_alone", conn=conn)
    death_context, death_contexts, settled_hp = await settle_lives(
        cs, outcome, primary_id, combat_cleared, queries, mutations, conn, primary_regenerated=primary_id in regenerated
    )

    if session.lifetime is not None:
        await play_fights.end(
            conn,
            session.lifetime.session_id,
            cs.combat_id,
            cs.round_number,
            outcome,
            fight_members,
            {context["player_id"] for context in death_contexts},
        )
    await combat_regeneration.publish_settled_hp(session, cs, sink, settled_hp)

    # Faction reputation from the combat OUTCOME (story-002 inc 5/6): killing an encounter
    # faction's members (victory) lowers standing; talking them down (deescalated) raises it.
    # Keyed on cs.faction_id (set at combat_init from the stance gate); one aggregate shift per
    # fight, atomic with the end tx. The KILL penalty only applies when the battlefield is
    # actually cleared (combat_cleared = all enemies fallen) — a DM-declared 'victory' with
    # faction enemies still standing must NOT dock killed_faction_member for kills that didn't
    # happen. De-escalation is a talk-down, so it gates on non-empty enemies, not on kills.
    # Homed here rather than in combat_deescalation because the outcome-driven write belongs with
    # the end transaction (player_id + faction_id + conn all in scope), not mid-combat.
    faction_outcome_applies = combat_cleared if outcome == "victory" else (outcome == "deescalated" and bool(enemies))
    if cs.faction_id and faction_outcome_applies:
        rep_event = "deescalated_faction" if outcome == "deescalated" else "killed_faction_member"
        for member_id in sorted(session.party.member_ids):
            await reputation_mutations.adjust_player_faction_reputation(
                member_id,
                cs.faction_id,
                reputation_shift(rep_event),
                f"combat_{outcome}",
                conn=conn,
            )

    await emit_or_publish(
        sink,
        session.room,
        E.COMBAT_ENDED,
        {
            "combat_id": cs.combat_id,
            "outcome": outcome,
            "xp_total": rewards.spoils.xp_total,
            **ability_facts,
        },
        event_bus=session.event_bus,
    )
    for pid in sorted({pid for pid, _ in rewards.item_recipients}):
        await sink.emit(
            session.room,
            E.INVENTORY_UPDATED,
            await inventory_payload(pid, queries=queries, conn=conn),
            event_bus=session.event_bus,
        )
    await _publish_sounds(session, [COMBAT_SOUND_EXPORTS[_STINGER_SOUND[outcome]]], sink=sink)

    return {
        "quest_updates": quest_updates,
        "authored": authored,
        **await encounter_registry.settlement_facts(cs, rewards.spoils.loot_pool, queries=queries, conn=conn),
        "xp_total": rewards.spoils.xp_total,
        "xp_granted": rewards.xp.xp_granted,
        "summary_xp_granted": rewards.xp.summary_xp_granted,
        "xp_by_player": rewards.xp.granted_by_player,
        "attribute_increases": rewards.xp.attribute_increases,
        "elective_choices": rewards.xp.elective_choices,
        "level_up_recipients": {ev.payload["player_id"] for ev in sink.captured if ev.event_type == E.LEVEL_UP},
        "milestone_grants": rewards.xp.milestone_grants,
        "specialization_fork": rewards.xp.specialization_fork,
        "defeated_enemies": rewards.spoils.defeated_enemies,
        "weapon_durability": weapon_durability,
        "death_context": death_context,
        "death_contexts": death_contexts,
        "primary_loot": rewards.primary_loot,
        "item_recipients": rewards.item_recipients,
        "primary_currency_gold": rewards.primary_currency_gold,
        "ward_light_synced": ward_light_synced,
        "resolved_location_ward": resolved_location_ward,
        "ability_facts": ability_facts,
        "concentration_updates": concentration_updates,
        "concentration_expired": concentration_expired,
    }


def _end_combat_finish(
    session: SessionData,
    cs: CombatState,
    outcome: str,
    end_data: dict,
) -> tuple:
    return combat_end_finish.finish(session, cs, outcome, end_data, _build_handoff_agent)
