"""Register the rider episode's scene roles."""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

from encounter_places import AtPlace, deferred
from first_episode_registration_ids import ENCOUNTER, FRAGMENT, INFIRMARY, MARKET, QUEST, SCENE
from scene_encounter_registry import SceneEncounter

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
        settle=deferred(lambda: import_module("first_episode"), "settle"),
        finish=deferred(lambda: import_module("first_episode"), "finish"),
        arrival=AtPlace(deferred(lambda: import_module("first_episode"), "enter"), ids=(MARKET,)),
        warm_context=deferred(lambda: import_module("first_episode"), "warm_context"),
        hint=AtPlace(deferred(lambda: import_module("first_episode"), "hint_scene"), ids=(MARKET, INFIRMARY)),
        whisper_candidates=deferred(lambda: import_module("first_episode"), "whisper_candidates"),
        whisper_delivered=deferred(lambda: import_module("first_episode"), "whisper_delivered"),
    )


def owns(state: CombatState) -> bool:
    return state.encounter_id == ENCOUNTER and state.location_id == INFIRMARY
