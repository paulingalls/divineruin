"""Post-commit combat settlement and gameplay handoff."""

import json
import logging
from collections.abc import Callable

from livekit.agents.llm import ChatContext
from livekit.agents.voice import Agent

import concentration_lifetime
import encounter_registry
import quest_progress
import scene_encounter_registry
from combat_down import sync_companion_consciousness
from region_types import REGION_CITY
from session_data import CombatState, SessionData

logger = logging.getLogger("divineruin.tools")


def finish(
    session: SessionData,
    cs: CombatState,
    outcome: str,
    end_data: dict,
    build_handoff_agent: Callable[[SessionData, str, ChatContext], Agent | None],
) -> tuple:
    """Clear session state and build the gameplay handoff after combat commits.

    No DB writes and no events, so nothing here is reachable on a rollback. Every mutation is
    synchronous; only the injected handoff builder can raise, and it must not escape past the
    already-cleared combat_state."""
    xp_total = end_data["xp_total"]
    xp_granted = end_data["xp_granted"]
    defeated_enemies = end_data["defeated_enemies"]

    # M18 story-003: reset EVERY member's per-encounter weapon flags (mirror combat_init).
    for member in session.party.members:
        member.weapon_used = False
        member.weapon_crit_vs_heavy = False
        member.unbound_raw_channeling_used = False
    sync_companion_consciousness(session, cs)
    concentration_lifetime.adopt(session, end_data.get("concentration_updates", {}))
    session.combat_state = None

    # Post-commit sync of the location-ward mirror: only when the dying encounter ward changed
    # wardedness (the in-tx half resolved and emitted the covering location scope). Deferred here so
    # a rolled-back phase leaves session.location_ward untouched, matching the combat_state contract.
    if end_data.get("ward_light_synced"):
        session.location_ward = end_data["resolved_location_ward"]

    # The exploration handoff follows the primary even when guests return to their own anchors.
    death_context = end_data.get("death_context")
    if death_context is not None:
        session.location_id = death_context["anchor"]

    session.record_event(f"Combat ended: {outcome}")
    # Folding award_xp onto the combat-exit Resolve (story-003) took its `record_event` with it,
    # so the DM's warm `[Recent: ...]` layer and the session-summary transcript fallback lost every
    # XP grant (debt fb14dced76f6). The speaker's own share, matching session_xp_earned below.
    if xp_granted > 0:
        session.record_event(f"Awarded {xp_granted} XP: combat at {cs.location_id}")
    if defeated_enemies:
        session.record_companion_memory(f"Fought {', '.join(defeated_enemies)} at {cs.location_id}: {outcome}")

    scene_facts, scene_cues = scene_encounter_registry.finish(session, end_data.get("scene_settlement"))

    session.session_xp_earned += end_data["summary_xp_granted"]
    for pid, share in end_data["xp_by_player"].items():
        session.record_player_metric(pid, "xp_earned", share)
    for pid, name in end_data["item_recipients"]:
        session.record_item_found(pid, name)

    loot = end_data.get("primary_loot", [])
    currency_gold = end_data.get("primary_currency_gold", 0)
    family_facts, family_cues = encounter_registry.settlement_response(end_data)
    death_contexts = end_data.get("death_contexts", [])
    response = {
        "scene_encounters": scene_facts,
        **family_facts,
        "outcome": outcome,
        "death_contexts": death_contexts,
        "xp_total": xp_total,
        # The XP is already GRANTED (M28 story-001) — there is no follow-up award call to cue.
        # The DM narrates the level-up beats from this response, not from the event bus:
        # milestone_grants voices each L10/15/20 auto-grant, and specialization_fork cues the L5
        # choice the generic select verb resolves.
        "xp_granted": xp_granted,
        "attribute_increases": end_data["attribute_increases"],
        "elective_choices": end_data["elective_choices"],
        "milestone_grants": end_data["milestone_grants"],
        "specialization_fork": end_data["specialization_fork"],
        "defeated_enemies": defeated_enemies,
        "weapon_durability": end_data["weapon_durability"],
        "loot": loot,
        "currency_gold": currency_gold,
    }
    if oath_changes := end_data.get("oath_changes"):
        response["oath_changes"] = oath_changes
    if expired := end_data.get("concentration_expired"):
        response["concentration_expired"] = expired
    response.update(end_data.get("ability_facts", {}))
    if judgment_rewards := end_data.get("judgment_rewards"):
        response["judgment_rewards"] = judgment_rewards
    logger.info(
        "end_combat result: %s, xp=%d granted (encounter total %d), loot=%d item(s), currency=%.1fgp",
        outcome,
        xp_granted,
        xp_total,
        len(loot),
        currency_gold,
    )

    summary_parts = [f"Combat resolved: {outcome}."]
    if (authored := end_data.get("authored")) is not None:
        authored.record_progress(session)
        response.update(authored.response())
        if speech := authored.speech():
            summary_parts.append(f"Speak the authored event cue once. {speech}")
    if residue := end_data.get("scene_residue"):
        response["scene_residue"] = residue
        summary_parts.extend(residue.values())
    summary_parts.extend(scene_cues)
    summary_parts.extend(family_cues)
    # The player's OWN share, not the encounter total — in a party the two differ, and narrating
    # the total would promise XP nobody received.
    if xp_granted > 0:
        summary_parts.append(f"XP earned: {xp_granted}.")
    if defeated_enemies:
        summary_parts.append(f"Defeated: {', '.join(defeated_enemies)}.")
    # Surface the haul so the DM can voice it (loot is a headline beat). Quantities collapse per
    # item id so a "2x Cured Hide" reads naturally rather than as two lines.
    if loot:
        qty_by_item: dict[str, int] = {}
        for drop in loot:
            qty_by_item[drop["item_id"]] = qty_by_item.get(drop["item_id"], 0) + drop["quantity"]
        summary_parts.append("Loot: " + ", ".join(f"{q}x {item}" for item, q in qty_by_item.items()) + ".")
    if currency_gold > 0:
        summary_parts.append(f"Currency: {currency_gold:.1f} gold.")

    quest_progress.finish_combat_quests(session, end_data, response, summary_parts)
    for revival in death_contexts:
        player_id = revival["player_id"]
        participant = cs.get_participant(player_id)
        identity = f"{participant.name} ({player_id})" if participant is not None else player_id
        summary_parts.append(
            f"{identity} died. Mortaen returned them at {revival['anchor']} with {revival['revive_hp']} HP. "
            f"Death count {revival['death_count']}. Cost tier {revival['tier']}."
        )
    summary_ctx = ChatContext()
    summary_ctx.add_message(role="system", content=" ".join(summary_parts))

    agent_type = session.pre_combat_agent_type or REGION_CITY
    session.pre_combat_agent_type = None
    return build_handoff_agent(session, agent_type, summary_ctx), json.dumps(response)
