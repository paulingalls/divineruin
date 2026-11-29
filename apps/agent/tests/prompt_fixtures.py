"""Shared sample rows for the prompt-layer tests.

Home for the location/NPC/quest rows that test_prompts and test_warm_prompt_regions both feed
to build_warm_layer. They live here rather than in either test module so the split of the warm
region tests out of test_prompts (500-line cap) did not fork a second, silently drifting copy.
Distinct from sample_fixtures.SAMPLE_LOCATION, whose exits carry a `requires` gate these
prompt tests do not want.
"""

from session_data import CombatParticipant, CombatState

SAMPLE_LOCATION = {
    "id": "accord_guild_hall",
    "name": "Guild Hall",
    "description": "Heavy oak doors open onto a hall.",
    "atmosphere": "busy, purposeful",
    "key_features": ["the main counter"],
    "hidden_elements": [],
    "exits": {"south": {"destination": "accord_market_square"}},
    "tags": ["guild"],
    "conditions": {
        "time_night": {
            "description_override": "The guild hall is dim and quiet.",
            "atmosphere": "hushed",
        }
    },
}

SAMPLE_NPC_RAW = {
    "id": "guildmaster_torin",
    "name": "Guildmaster Torin",
    "role": "guild hall master",
    "default_disposition": "neutral",
    "voice_notes": "deep baritone",
    "schedule": {"07:00-22:00": "accord_guild_hall"},
}

SAMPLE_QUEST = {
    "quest_id": "greyvale_anomaly",
    "quest_name": "The Greyvale Anomaly",
    "type": "main",
    "updated_at": None,
    "current_stage": 1,
    "stages": [
        {
            "id": 0,
            "objective": "Investigate the strange lights.",
            "completion_conditions": {"type": "location_reached", "location": "millhaven"},
        },
        {
            "id": 1,
            "objective": "Find the source of the anomaly.",
            "completion_conditions": {"type": "location_reached", "location": "millhaven"},
        },
    ],
}


def sample_combat_state(round_number: int = 1, **enemy_overrides: object) -> CombatState:
    """A two-participant fight — Kael (player) vs Grosh (enemy), both at full HP.

    ``enemy_overrides`` set attributes on Grosh, so a caller states only what it is testing
    (``hp_current=8``, ``is_fallen=True``). Lives here for the same reason the rows above do:
    the fight reaches the DM through warm_prompts.format_combat_hot_line, and the agent,
    prompt-region and cache-prefix test modules were each carrying a copy of this builder.
    """
    kael = CombatParticipant(id="p_kael", name="Kael", type="player", initiative=18, hp_current=20, hp_max=20, ac=14)
    grosh = CombatParticipant(id="grosh", name="Grosh", type="enemy", initiative=9, hp_current=20, hp_max=20, ac=12)
    for key, value in enemy_overrides.items():
        setattr(grosh, key, value)
    return CombatState(
        combat_id="c1",
        participants=[kael, grosh],
        initiative_order=["p_kael", "grosh"],
        round_number=round_number,
    )
