"""Register the rider episode's scene roles."""

from __future__ import annotations

from typing import TYPE_CHECKING

from scene_encounter_registry import SceneEncounter, deferred

if TYPE_CHECKING:
    from combat_state import CombatState


def register() -> SceneEncounter:
    return SceneEncounter(
        "first_episode",
        owns,
        settle=deferred("first_episode", "settle"),
        finish=deferred("first_episode", "finish"),
        arrival=deferred("first_episode", "enter"),
        warm_context=deferred("first_episode", "warm_context"),
        hint=deferred("first_episode", "hint_scene"),
        whisper_candidates=deferred("first_episode", "whisper_candidates"),
        whisper_delivered=deferred("first_episode", "whisper_delivered"),
    )


def owns(state: CombatState) -> bool:
    from first_episode import ENCOUNTER, INFIRMARY

    return state.encounter_id == ENCOUNTER and state.location_id == INFIRMARY
