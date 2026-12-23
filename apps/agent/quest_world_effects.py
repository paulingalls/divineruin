"""Deterministic world effects declared by a quest stage."""

import logging
import re

import asyncpg
from livekit.agents.llm import ToolError

import db_content_queries
import db_mutations
import db_mutations_reputation
import db_relationship_queries
import event_types as E
from companion_refusal import get_companion_refusal
from disposition import build_disposition_changed_payload, resolve_disposition, resolve_disposition_target
from npcs import disposition_npc_id
from reputation import reputation_shift
from role_archetypes import shift_disposition
from session_data import SessionData
from world_effect_targets import COMPANION_SHORTHAND

logger = logging.getLogger("divineruin.tools")


_EFFECT_DISPOSITION_RE = re.compile(r"^(\w+)_disposition\s*([+-]\d+)$")
_EFFECT_REPUTATION_RE = re.compile(r"^(\w+)_reputation\s+(\w+)$")


COMPANION_SHARE = "show_companion"


def decision_options(condition: dict, *, companion_refused: bool) -> dict:
    options = condition["options"]
    if companion_refused:
        return {key: option for key, option in options.items() if key != COMPANION_SHARE}
    return options


# Solo text for a stage whose authored copy assumes a companion. It lives here, not in
# quests.json, by the story's no-content-edit ruling. `authored` pins the options and
# text it was written against, so a content edit fails the content-validation test instead of
# leaving a stale solo copy.
SOLO_STAGE_TEXT = {
    ("greyvale_anomaly", "stage_artifact_choice"): {
        "options": frozenset({"keep_artifact", COMPANION_SHARE}),
        "authored": (
            "Decide whether to keep the artifact secret or show it to your companion.",
            (
                "The tablet warms your hand. Your companion has gone quiet.",
                "Take a breath. Think about who you want to know what we found.",
                "Decide whether to keep the tablet secret or show it to your companion.",
            ),
        ),
        "objective": "Decide what to do with the artifact.",
        "hints": ["The tablet warms your hand.", "", "Decide what to do with the artifact."],
    },
}


def project_quest_without_companion(quest: dict) -> dict:
    quest_id = quest["quest_id"] if "quest_id" in quest else quest["id"]
    stages = []
    projected = quest
    for stage in quest["stages"]:
        condition = stage.get("completion_conditions", {})
        options = condition.get("options", {})
        solo = SOLO_STAGE_TEXT.get((quest_id, stage["id"]))
        if solo is None:
            if COMPANION_SHARE in options:
                raise RuntimeError(f"{quest_id}.{stage['id']} offers {COMPANION_SHARE} but has no SOLO_STAGE_TEXT")
            stages.append(stage)
            continue
        authored = (stage.get("objective"), tuple(quest.get("global_hints", {}).get(stage["id"], ())))
        if set(options) != solo["options"] or authored != solo["authored"]:
            raise RuntimeError(
                f"SOLO_STAGE_TEXT for {quest_id}.{stage['id']} was written against other authored options or text; "
                "rewrite its solo copy"
            )
        stage = {
            **stage,
            "objective": solo["objective"],
            "completion_conditions": {**condition, "options": decision_options(condition, companion_refused=True)},
        }
        projected = {**projected, "global_hints": {**projected["global_hints"], stage["id"]: list(solo["hints"])}}
        stages.append(stage)
    return {**projected, "stages": stages} if projected is not quest else quest


def quests_for_player(player: dict | None, quests: list[dict]) -> list[dict]:
    if player is not None and get_companion_refusal(player) is not None:
        return [project_quest_without_companion(quest) for quest in quests]
    return quests


def decision_option(condition: dict, option_id: str | None, *, companion_refused: bool = False) -> dict | None:
    if condition.get("type") != "decision_made":
        if option_id is not None:
            raise ToolError("This stage is not a decision; omit option_id.")
        return None
    if option_id not in condition["options"]:
        options = decision_options(condition, companion_refused=companion_refused)
        raise ToolError(f"Choose option_id for {condition['decision']}. Valid options: {', '.join(options)}.")
    if companion_refused and option_id == COMPANION_SHARE:
        raise ToolError("The player declined their companion and cannot show them the artifact.")
    return condition["options"][option_id]


async def _apply_world_effects(
    effects: list[str],
    session: SessionData,
    pending_events: list[tuple[str, dict]],
    conn: asyncpg.Connection | asyncpg.Pool | None = None,
    *,
    mutations=db_mutations,
    relationship_queries=db_relationship_queries,
    content=db_content_queries,
    reputation_mutations=db_mutations_reputation,
    party_ids: tuple[str, ...] | None = None,
    pending_notes: list[str] | None = None,
    actor_id: str | None = None,
) -> None:
    """Parse and apply deterministic world_effects from quest on_complete."""
    record_note = session.record_event if pending_notes is None else pending_notes.append
    actor_id = actor_id if actor_id is not None else session.acting_player_id
    party_ids = party_ids if party_ids is not None else tuple(session.party.member_ids)
    for effect_str in effects:
        if effect_str.startswith("set_flag:"):
            parts = effect_str.split(":")
            if len(parts) != 3 or not re.fullmatch(r"\w+", parts[1]) or not parts[2].strip():
                raise ValueError(f"Malformed flag effect: {effect_str}")
            raw = parts[2]
            value = {"true": True, "false": False}.get(raw)
            if value is None:
                value = int(raw) if re.fullmatch(r"-?\d+", raw) else raw
            for pid in party_ids:
                await mutations.set_player_flag(pid, parts[1], value, conn=conn)
            continue
        m = _EFFECT_DISPOSITION_RE.match(effect_str)
        if m:
            shorthand, delta_str = m.group(1), int(m.group(2))
            if shorthand == COMPANION_SHORTHAND:
                if session.companion is None:
                    raise ToolError("This effect requires a bound companion.")
                npc_id = session.companion.id
                npc_name, default_disposition = session.companion.name, "neutral"
            else:
                npc_id = disposition_npc_id(shorthand)
                npc_name, default_disposition, _ = await resolve_disposition_target(
                    npc_id, session.companion, content_mod=content
                )
            reason = f"world_effect: {effect_str}"
            for pid in party_ids:
                current = await resolve_disposition(
                    npc_id,
                    pid,
                    conn=conn,
                    relationship_queries_mod=relationship_queries,
                    default_disposition=default_disposition,
                )
                new_disp = shift_disposition(current, delta_str, off_ladder="neutral")
                await mutations.set_npc_disposition(npc_id, pid, new_disp, reason, conn=conn)
                if pid == actor_id:
                    pending_events.append(
                        (
                            E.DISPOSITION_CHANGED,
                            build_disposition_changed_payload(npc_id, npc_name, current, new_disp, reason),
                        )
                    )
                logger.info("World effect: %s disposition %s → %s", npc_id, current, new_disp)
            continue

        m = _EFFECT_REPUTATION_RE.match(effect_str)
        if m:
            faction_id, event_type = m.group(1), m.group(2)
            faction = await content.get_faction(faction_id)
            if faction is None:
                raise ValueError(f"Unknown faction in world effect: {effect_str}")
            try:
                delta = reputation_shift(event_type)
            except ValueError as exc:
                raise ValueError(f"Unknown reputation world effect: {effect_str}") from exc
            for pid in party_ids:
                new_value = await reputation_mutations.adjust_player_faction_reputation(
                    pid, faction_id, delta, f"world_effect: {effect_str}", conn=conn
                )
                if pid == actor_id:
                    record_note(f"{faction_id} reputation {delta:+d} → {new_value} ({event_type})")
                logger.info("World effect: %s reputation %+d → %s", faction_id, delta, new_value)
            continue

        if effect_str == "event:god_whisper:player_patron":
            pending_events.append((E.WORLD_EVENT, {"event_id": "god_whisper:player_patron"}))
            continue

        raise ValueError(f"Unknown world effect: {effect_str}")
