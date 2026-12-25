"""Dynamic prompt builders — warm layer, hot-line renderers, affect context, quest objectives."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

import ability_participant_registry
import db_exit_queries
import db_quest_queries
import db_relationship_queries
import scene_encounter_registry
from combat_resolution import hp_threshold_status
from companion_relationship import effective_tier_rank, tier_name
from exit_policy import exit_allowed
from guidance_ladder import QuestObjective, current_stage, rank_objectives, stage_target_location
from market_phase import MarketEntry
from region_types import REGION_CITY, REGION_DUNGEON, REGION_WILDERNESS
from sanitize import sanitize_for_prompt
from session_data import CombatState
from training_slot_refusal import training_cycle_name

if TYPE_CHECKING:
    from hollowed_hallucinations import PlayerHallucination
    from session_data import CompanionState


def format_affect_context(affect: dict) -> str:
    """Format an affect vector as a compact bracketed string for hot layer injection."""
    eng = affect.get("engagement", {})
    energy = affect.get("energy", {})
    style = affect.get("interaction_style", {})
    turn = affect.get("turn_number", 0)
    calibration = affect.get("calibration_confidence", "low")

    parts = [
        f"engagement: {eng.get('level', '?')}, trend: {eng.get('trend', '?')}",
    ]

    eng_signals = eng.get("signals", [])
    if eng_signals:
        parts.append(f"signals: {', '.join(eng_signals)}")

    rate = energy.get("speech_rate_wps")
    if rate is not None:
        rate_str = f"speech rate: {rate} wps"
        rate_vs = energy.get("rate_vs_baseline", "n/a")
        if rate_vs != "n/a":
            rate_str += f" ({rate_vs} vs baseline)"
        parts.append(rate_str)

    mode = style.get("mode", "?")
    parts.append(f"mode: {mode}")

    latency = affect.get("response_latency_ms", 0)
    if latency > 0:
        lat_str = f"response latency: {latency}ms"
        lat_vs = affect.get("latency_vs_baseline", "n/a")
        if lat_vs != "n/a":
            lat_str += f" ({lat_vs})"
        parts.append(lat_str)

    cal_note = ""
    if calibration == "low":
        cal_note = " (low confidence — still calibrating)"
    elif calibration == "medium":
        cal_note = " (medium confidence — calibrating)"

    return f"[Player Affect — turn {turn}{cal_note}: {'; '.join(parts)}]"


def quest_objective(quest: dict) -> str:
    """Extract the current objective string from a quest dict."""
    stages = quest.get("stages", [])
    idx = quest.get("current_stage", 0)
    if 0 <= idx < len(stages):
        return stages[idx].get("objective", "")
    return ""


def quest_finish_line(quest: dict, npc_locations: dict[str, str | None]) -> str:
    index = quest.get("current_stage", 0)
    stage = quest["stages"][index]
    condition = stage["completion_conditions"]
    kind = condition["type"]
    advance = f'call update_quest(quest_id="{quest["quest_id"]}", new_stage_id={index + 1})'
    if kind == "location_reached":
        return f"completed on arrival at {condition['location']}"
    if kind == "knowledge_acquired":
        facts = ", ".join(condition["required_info"])
        sources = ", ".join(condition["sources"])
        return f"once the player has learned {facts} from {sources}, {advance}"
    if kind == "combat_completed":
        return (
            f'when the fight begins, start it with enter_mode(mode="combat", '
            f'encounter_id="{condition["encounter"]}"); finish with outcome {condition["outcome"]}'
        )
    if kind == "item_discovered":
        return f"completed automatically when the player discovers {', '.join(condition['items'])} at {condition['location']}"
    if kind == "npc_interaction":
        target = stage_target_location(stage, npc_locations)
        place = f" at {target}" if target is not None else ""
        return f"once the player speaks with {condition['npc']}{place} about {condition['topic']}, {advance}"
    if kind == "decision_made":
        options = "; ".join(
            f'{key}: {option["description"]} — call update_quest(quest_id="{quest["quest_id"]}", '
            f'new_stage_id={index + 1}, option_id="{key}")'
            for key, option in condition["options"].items()
        )
        return f"ask the player aloud to decide {condition['decision']}; {options}"
    raise ValueError(f"Quest {quest['quest_id']} stage {index}: unknown completion condition {kind!r}")


CORRUPTION_GUIDANCE: dict[int, str] = {
    1: (
        "HOLLOW CORRUPTION — Stage 1\n"
        "Ambient sounds are sparser. Describe longer silences, emptiness. "
        "Pauses where there should be birdsong. The world is holding its breath."
    ),
    2: (
        "HOLLOW CORRUPTION — Stage 2\n"
        "Sounds come from wrong distances. Echo is unreliable. "
        "Footsteps sound twice — once underfoot, once from somewhere else. "
        "Distances feel compressed or stretched."
    ),
    3: (
        "HOLLOW CORRUPTION — Stage 3\n"
        "New sounds intrude — subsonic hum, metallic resonances, a pitch "
        "that doesn't belong to any instrument. Wrongness is pervasive. "
        "Brief moments where two versions of reality overlap."
    ),
}


# REGION_REGISTER — the ambient narration register per region, keyed by the Stage's
# region_type. This was formerly spliced into the system prompt (one prompt per region);
# moving it here keeps build_system_prompt region-agnostic so the cached static layer
# survives region moves, and ties region flavor to the location (the Stage) as the single
# source of truth. The "## X Mode" header is gone — the REGISTER section label replaces it.
REGION_REGISTER: dict[str, str] = {
    REGION_WILDERNESS: (
        "You are narrating wilderness travel and exploration. Paced, atmospheric, "
        "tension-aware narration. Sound and smell dominate over sight — the player "
        "is traveling eyes-closed.\n"
        "\n"
        "Narration style:\n"
        "- Describe the landscape, terrain, and wildlife signs. Narrate the supplied weather.\n"
        "- No NPC commerce rules apply. There are no shopkeepers out here.\n"
        "- No social context rules. Wilderness encounters are about survival and discovery.\n"
        "\n"
        "Travel pacing: compress routine travel to one sentence per location. Save "
        "full narration for encounters, discoveries, and destination arrivals.\n"
        "\n"
        "If a companion is present, let them point out danger and share stories along the road."
    ),
    REGION_DUNGEON: (
        "You are narrating dungeon exploration. Terse, tense, sensory-heavy narration. "
        "Short sentences. Every sound matters. Echo and dripping water. The darkness "
        "presses close.\n"
        "\n"
        "Narration style:\n"
        "- Emphasize what the player hears and feels. Sight is limited.\n"
        "- Hidden elements are everywhere. Reward careful exploration.\n"
        "- Traps and puzzles are narrated through sensory clues, never revealed directly.\n"
        "- No social context rules. No commerce. No casual NPC conversation.\n"
        "- The Hollow's corruption is strongest here. Describe its effects on the senses: "
        "sounds from wrong distances, metallic tastes, moments where reality overlaps.\n"
        "\n"
        'When a trap springs or a hazard threatens the player, call check with kind="save", '
        "the save type, DC, and what happens on failure. Narrate the danger, never "
        "the numbers.\n"
        "\n"
        "A present companion who can speak keeps to short, alert whispers."
    ),
    REGION_CITY: (
        "When the player asks about learning, training, improving a skill, or finding a "
        "mentor, point them toward the settlement's training hall and lead them there "
        "(move_player). The mentor and the actual training happen once they arrive — "
        "don't promise specific programs before they're in front of the trainer."
    ),
}


def format_training_section(active_cycles: list[dict]) -> str | None:
    """Render the ACTIVE TRAINING warm-layer block, or None when there are none.

    Input is training rows already filtered to non-complete cycles. Surfaces each
    cycle's id (so the DM can pass it to resolve_activity(kind="training")) plus its state;
    awaiting_decision cycles also surface the midpoint prompt and options.
    """
    if not active_cycles:
        return None
    lines = ["ACTIVE TRAINING"]
    for cycle in active_cycles:
        lines.append(f"- {training_cycle_name(cycle)} (id: {cycle['id']}) — {cycle['state']}")
        if cycle["state"] == "awaiting_decision":
            data = cycle["data"]
            prompt = data.get("decision_prompt")
            if prompt:
                lines.append(f"  Midpoint decision needed: {prompt}")
            options = data.get("decision_options") or []
            if options:
                rendered = ", ".join(f"{o['label']} ({o['id']})" for o in options)
                lines.append(f"  Options: {rendered}")
    return "\n".join(lines)


def format_crafting_decisions(player_id: str, resolved_activities: list[dict]) -> str | None:
    crafts = []
    for activity in resolved_activities:
        if activity["activity_type"] == "crafting" and (options := activity["decision_options"]):
            outcome = activity["outcome"]
            name = outcome.get("crafted_item_name") or (activity.get("parameters") or {}).get("result_item_name")
            labels = ", ".join(f"{option['label']} ({option['id']})" for option in options)
            crafts.append(f"- {name or 'Crafting project'} (id: {activity['id']}) — {labels}")
    if not crafts:
        return None
    return "\n".join(
        [
            f"FINISHED CRAFTS — Player {player_id}",
            *crafts,
            "Read the offered labels aloud and wait for the player's choice. In exploration, "
            'use enter_mode(mode="dispatch", encounter_id=""). Then call '
            'resolve_activity(kind="crafting", id=<activity id>, decision=<chosen option id>).',
        ]
    )


async def build_warm_layer(
    location_id: str,
    player_id: str,
    world_time: str,
    companion: CompanionState | None = None,
    quests: list[dict] | None = None,
    corruption_level: int = 0,
    location: dict | None = None,
    npcs_raw: list[dict] | None = None,
    scene_cache: dict[str, dict] | None = None,
    training_by_player: dict[str, list[dict]] | None = None,
    scene_contexts: dict[str, scene_encounter_registry.SceneWarmContext] | None = None,
    party_member_ids: tuple[str, ...] | None = None,
    quest_decisions: dict[str, dict[str, str]] | None = None,
    hallucinations: list[PlayerHallucination] | None = None,
    resolved_activities_by_player: dict[str, list[dict]] | None = None,
    players: dict[str, dict] | None = None,
    away_npcs: list[dict] | None = None,
    npc_locations: dict[str, str | None] | None = None,
    market: list[MarketEntry] | None = None,
    *,
    instant: datetime | None = None,
) -> str:
    import asyncio

    import aethos_clock
    import db_content_queries
    import db_queries
    from errand_risk import numeric_to_danger
    from npc_presence import quest_npc_locations, reinvitation_facts, whereabouts_text
    from quest_world_effects import quests_for_player
    from tool_support import _location_for_narration, _npc_summary, location_for_period
    from weather import weather_scene_segment

    if instant is None:
        instant = aethos_clock.now()
    sections: list[str] = []
    for quest_id, decisions in (quest_decisions or {}).items():
        quest = await db_content_queries.get_quest(quest_id)
        if quest is None:
            raise ValueError(f"Remembered decision references missing quest {quest_id!r}")
        conditions = [stage.get("completion_conditions", {}) for stage in quest["stages"]]
        options = {
            condition["decision"]: condition["options"]
            for condition in conditions
            if condition.get("type") == "decision_made"
        }
        for decision, option in decisions.items():
            fact = f"REMEMBERED DECISION — {quest_id}.{decision} = {option}"
            try:
                selected = options[decision][option]
            except KeyError as exc:
                raise ValueError(f"Unknown {fact}") from exc
            if knowledge := selected.get("companion_knowledge"):
                fact += f". {knowledge}"
            sections.append(fact)

    if location is None or npcs_raw is None:
        if quests is None:
            location, npcs_raw, quests = await asyncio.gather(
                db_content_queries.get_location(location_id),
                db_queries.get_npcs_at_location(location_id, player_id=player_id),
                db_quest_queries.get_active_player_quests(player_id),
            )
        else:
            location, npcs_raw = await asyncio.gather(
                db_content_queries.get_location(location_id),
                db_queries.get_npcs_at_location(location_id, player_id=player_id),
            )
    elif quests is None:
        quests = await db_quest_queries.get_active_player_quests(player_id)

    # The Stage (§7): narration + register + affordances-grouped-by-verb + scene band.
    if location:
        location = location_for_period(location, world_time)
        narr = _location_for_narration(location)
        sections.append(
            f"CURRENT SCENE — {narr.get('name', location_id)} ({world_time})\n"
            f"{narr.get('description', '')}\n"
            f"Atmosphere: {narr.get('atmosphere', '')}"
        )

        if market:
            sections.append(
                "LOCAL MARKET\n" + "\n".join(f"{entry['name']} ({entry['phase']}): {entry['line']}" for entry in market)
            )

        # REGISTER — Region: the ambient narration register for this Stage's region,
        # sourced from the location's region_type (the Stage dict), not a caller param, so
        # region and register can never disagree. Region is ambient; the scene register
        # (below) is quest-specific and refines it, so it lands after — the more-specific
        # guidance reads as the final word.
        region = location.get("region_type", REGION_CITY)
        region_register = REGION_REGISTER.get(region)
        if region_register:
            sections.append(f"REGISTER — Region: {region.capitalize()}\n{region_register}")

        # REGISTER — DM persona guidance from the active scene's instructions (may be absent).
        active_scene = None
        if scene_cache:
            from scene_tools import get_active_scene_for_context

            active_scene = scene_encounter_registry.hint_scene(scene_cache, scene_contexts or {}, location_id)
            if active_scene is None:
                active_scene = get_active_scene_for_context(scene_cache, quests or [], location)
        if active_scene:
            sections.append(f"REGISTER — {active_scene['name']}\n{active_scene['instructions']}")

        # AFFORDANCES — the Stage's nouns grouped by the verb that consumes them. Gated exits
        # (exit.requires) render under check, not go, until their requirement is MET — then they
        # promote to go; key_features are check targets. Hidden elements are never listed — they
        # surface via discovery (the hot layer).
        exits = narr.get("exits", {})
        roster = party_member_ids if party_member_ids is not None else (player_id,)
        facts = await db_exit_queries.load_exit_facts(roster) if any(e.get("requires") for e in exits.values()) else {}
        go_exits: list[str] = []
        locked_exits: list[tuple[str, dict]] = []
        for direction, exit_entry in exits.items():
            if not exit_allowed(exit_entry.get("requires"), facts):
                locked_exits.append((direction, exit_entry))
            else:
                go_exits.append(f"{direction} → {exit_entry.get('destination', 'unknown')}")

        if facts := reinvitation_facts(npcs_raw or [], player_id):
            action = facts["action"]
            lead = f" {facts['lead']}" if "lead" in facts else ""
            sections.append(
                f"For player {player_id} only — {facts['name']} ({facts['npc_id']}).{lead} "
                f'On their spoken request, select(choice_id="{action["choice_id"]}", option="{action["option"]}").'
            )

        address_lines: list[str] = []
        if npcs_raw and region == REGION_CITY:
            npc_ids = [npc["id"] for npc in npcs_raw]
            dispositions = await db_relationship_queries.get_npc_dispositions(npc_ids, player_id)
            for npc in npcs_raw:
                disposition = dispositions.get(npc["id"]) or str(npc.get("default_disposition", "neutral"))
                s = _npc_summary(npc, disposition)
                address_lines.append(f"{s['name']} ({s['role']}) — {s['disposition']}")

        advance_lines = []
        deciding_players = party_member_ids or (player_id,)
        if npc_locations is None:
            npc_locations = await quest_npc_locations(map(current_stage, quests or []), instant)
        for objective in rank_objectives(quests or [], location_id, npc_locations):
            quest = objective.quest
            stage_index = quest.get("current_stage", 0)
            by_player = {pid: quests_for_player((players or {}).get(pid), [quest])[0] for pid in deciding_players}
            if all(projected["stages"][stage_index] is objective.stage for projected in by_player.values()):
                advance_lines.append(f"{objective.summary} — {quest_finish_line(quest, npc_locations)}")
            else:
                for pid, projected in by_player.items():
                    stage = projected["stages"][stage_index]
                    summary = QuestObjective(projected, stage).summary
                    advance_lines.append(
                        f"For player {pid} — {summary} — {quest_finish_line(projected, npc_locations)}"
                    )

        check_targets = [str(f) for f in narr.get("key_features", [])]
        # Locked exits surface as check targets, but NOT their raw `requires` — that string
        # names flags and undiscovered hidden-element ids,
        # which §7 keeps out of the DM-facing layer (same rule as _location_for_narration's
        # hidden-element exclusion). Use the exit's DM-safe blocked_hint when content provides
        # one, else a bare "(locked)".
        check_targets += [
            f"{d} (locked: {e['blocked_hint']})" if e.get("blocked_hint") else f"{d} (locked)" for d, e in locked_exits
        ]

        affordances = [f"AFFORDANCES — host player {player_id}"]
        if go_exits:
            affordances.append("  go: " + ", ".join(go_exits))
        if address_lines:
            affordances.append("  address: " + "; ".join(address_lines))
        if away_npcs:
            affordances.append(
                "  Away: "
                + " | ".join(
                    f"{' '.join(sanitize_for_prompt(npc['name'], max_len=100).split())} ({sanitize_for_prompt(npc['id'])}) "
                    f"{whereabouts_text(npc)}"
                    for npc in away_npcs
                )
            )
        if advance_lines:
            affordances.append("  advance_quest: " + "; ".join(advance_lines))
            affordances.append("  If asked what we were doing, speak these journal objectives in order.")
        if check_targets:
            affordances.append("  check: " + "; ".join(check_targets))
        if len(affordances) > 1:
            sections.append("\n".join(affordances))

        # Narration uses a danger band. The number belongs to mechanics and the HUD.
        scene_bits = [world_time]
        if ambient := location["ambient_sounds"]:
            scene_bits.append(f"ambient: {ambient}")
        if weather_segment := weather_scene_segment(location, instant):
            scene_bits.append(weather_segment)
        scene_bits.append(f"danger: {numeric_to_danger(location.get('danger_level'))}")
        sections.append("SCENE — " + " | ".join(scene_bits))

    for member_id in party_member_ids if party_member_ids is not None else (player_id,):
        if training_section := format_training_section((training_by_player or {}).get(member_id, [])):
            sections.append(f"Player {member_id}\n{training_section}")

    for member_id, activities in (resolved_activities_by_player or {}).items():
        if party_member_ids is not None and member_id not in party_member_ids:
            continue
        if crafting := format_crafting_decisions(member_id, activities):
            sections.append(crafting)

    # Companion state
    if companion is not None and companion.is_present:
        conscious_str = "yes" if companion.is_conscious else "no"
        companion_lines = [
            f"SESSION COMPANION — {companion.name} (host player {player_id})",
            f"Emotional state: {companion.emotional_state}",
            f"Relationship tier: {tier_name(effective_tier_rank(companion.session_count, companion.affinity))}",
            f"Conscious: {conscious_str}",
        ]
        recent_memories = companion.session_memories[-5:]
        if recent_memories:
            companion_lines.append("Recent memories: " + "; ".join(recent_memories))
        sections.append("\n".join(companion_lines))

    for entry in hallucinations or ():
        name = sanitize_for_prompt(entry["name"])
        sections.append(
            f"HOLLOWED HALLUCINATION — {name}\n"
            f"Only this character senses this. Weave it in once, at a quiet moment, addressed to {name}; "
            f"do not repeat it each turn. {entry['description']}"
        )

    # Hollow corruption
    if corruption_level > 0:
        guidance = CORRUPTION_GUIDANCE.get(corruption_level)
        if guidance:
            sections.append(guidance)

    return "\n\n".join(sections)


def format_combat_hot_line(combat_state: CombatState | None) -> str | None:
    """Render the fight as ONE hot-layer line — zero I/O.

    Hot, not warm: the warm layer is injected via update_instructions, which moves the
    system block and so invalidates the whole cached prefix behind it. This line rides the
    turn context as a message, after the breakpoint, so a round costs a cache READ.
    """
    if combat_state is None:
        return None
    combatants = []
    for pid in combat_state.initiative_order:
        p = combat_state.get_participant(pid)
        if p is not None:
            status = hp_threshold_status(p.hp_current, p.hp_max)
            status += ability_participant_registry.hot_line(p)
            combatants.append(f"{p.name}({status})")
    return f"[COMBAT Round {combat_state.round_number}: {', '.join(combatants)}]"


def build_full_prompt(static_layer: str, warm_layer: str) -> str:
    parts = [static_layer]
    if warm_layer:
        parts.append(warm_layer)
    return "\n\n---\n\n".join(parts)
