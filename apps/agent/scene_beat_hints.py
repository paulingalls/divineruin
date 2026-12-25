"""Legacy idle speech for sessions without an active quest stage."""

from __future__ import annotations

from time import time
from typing import TYPE_CHECKING

import scene_encounter_registry
from bg_speech import COMPANION_IDLE_SECS
from companion_prompts import build_companion_cue

if TYPE_CHECKING:
    from session_data import SessionData


def companion_idle(sd: SessionData) -> str | None:
    if not sd.companion_can_act:
        return None
    companion = sd.companion
    if companion is None:
        return None
    if sd.in_combat:
        return None
    if companion.last_speech_time <= 0:
        return None

    silence = time() - companion.last_speech_time
    if silence >= COMPANION_IDLE_SECS:
        companion.last_speech_time = time()
        return build_companion_cue(
            companion,
            "makes an idle observation about the surroundings or something on their mind.",
            companion.emotional_state,
        )
    return None


def hint_scene(
    scene_cache: dict[str, dict],
    contexts: dict[str, scene_encounter_registry.SceneWarmContext],
    location_id: str,
    open_scene_ids: tuple[str, ...],
) -> dict | None:
    for scene_id in open_scene_ids:
        if (scene := scene_cache.get(scene_id)) and location_id in scene.get("hint_locations", ()):
            return scene
    return scene_encounter_registry.hint_scene(scene_cache, contexts, location_id)


def scene_beat_hint(
    sd: SessionData,
    scene_cache: dict[str, dict],
    quests: list[dict],
    scene_contexts: dict[str, scene_encounter_registry.SceneWarmContext],
    state: dict,
    *,
    open_scene_ids: tuple[str, ...] = (),
) -> str | None:
    if sd.in_combat:
        return None
    if sd.last_player_speech_time <= 0:
        return None

    from scene_tools import get_active_scene_for_context

    scene = hint_scene(scene_cache, scene_contexts, sd.location_id, open_scene_ids)
    if scene is None:
        scene = get_active_scene_for_context(scene_cache, quests, None)
    if scene is None:
        return None

    beats = scene.get("beats", [])
    if not beats:
        return None

    if state.get("scene_id") != scene["id"]:
        state.update(scene_id=scene["id"], beat_index=0, hint_index=0, last_hint_time=0.0)

    beat_idx = state["beat_index"]
    if beat_idx >= len(beats):
        return None

    beat = beats[beat_idx]
    hints = beat.get("companion_hints", [])
    hint_idx = state["hint_index"]

    if hint_idx >= len(hints):
        state["beat_index"] += 1
        state["hint_index"] = 0
        state["last_hint_time"] = 0.0
        return None

    delay = beat.get("hint_delay_seconds", 45)

    baseline = max(sd.last_player_speech_time, sd.last_agent_speech_end)
    if state["last_hint_time"] > 0:
        baseline = max(baseline, state["last_hint_time"])

    silence = time() - baseline
    if silence < delay:
        return None

    hint_text = hints[hint_idx]
    state["hint_index"] = hint_idx + 1
    state["last_hint_time"] = time()

    if sd.companion_can_act and sd.companion:
        sd.companion.last_speech_time = time()
        return build_companion_cue(
            sd.companion,
            f"offers this guidance: {hint_text}",
            sd.companion.emotional_state,
        )
    return None
