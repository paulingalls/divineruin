"""Register the rider episode's scene roles."""

from __future__ import annotations

from typing import TYPE_CHECKING

from first_episode_registration_ids import ENCOUNTER, FRAGMENT, INFIRMARY, MARKET, QUEST, SCENE
from scene_encounter_registry import SceneEncounter, deferred

if TYPE_CHECKING:
    from combat_state import CombatState


def register() -> SceneEncounter:
    return SceneEncounter(
        "first_episode",
        owns,
        {
            "items": (FRAGMENT,),
            "locations": (
                MARKET,
                INFIRMARY,
            ),
            "scenes": (SCENE,),
            "encounter_templates": (ENCOUNTER,),
            "quests": (QUEST,),
        },
        settle=deferred("first_episode", "settle"),
        finish=deferred("first_episode", "finish"),
        arrival=deferred("first_episode", "enter"),
        warm_context=deferred("first_episode", "warm_context"),
        hint=deferred("first_episode", "hint_scene"),
        whisper_candidates=deferred("first_episode", "whisper_candidates"),
        whisper_delivered=deferred("first_episode", "whisper_delivered"),
    )


def owns(state: CombatState) -> bool:
    return state.encounter_id == ENCOUNTER and state.location_id == INFIRMARY
