"""Render prompts from the selected world and companion catalogs."""

import json
from pathlib import Path

from companion_profiles_config_fixture import load_fixture_config, setup_companion_profiles_config_fixture
from livekit.agents import Agent
from pack_files import pack_file, party_companion, selected_combat_world, town_location


def prompt_baseline_path() -> Path:
    filename = selected_combat_world("prompt_split_baseline.json", "prompt_split_baseline_shipped.json")
    return Path(__file__).parent / "fixtures" / filename


def authored_opening() -> dict:
    world = json.loads(pack_file("prompt_world.json").read_text())
    scenes = json.loads(pack_file("scenes.json").read_text())
    return next(row for row in scenes if row["id"] == world["opening_scene_id"])


def text_instructions(agent: Agent) -> str:
    instructions = agent.instructions
    assert isinstance(instructions, str)
    return instructions


def render_prompts() -> dict[str, str]:
    from blacksmith_agent import BlacksmithAgent
    from combat_agent import CombatAgent
    from companion_prompts import (
        _non_verbal_note,
        build_companion_cue,
        build_companion_prompt,
        companion_voice_directive,
        is_companion_cue,
    )
    from creation_agent import CreationAgent
    from dispatch_agent import DispatchAgent
    from exploration_agent import ExplorationAgent
    from guided_scene_agent import GuidedSceneAgent
    from merchant_agent import MerchantAgent
    from mode_prompts import (
        BLACKSMITH_PROMPT,
        DISPATCH_MODE_PROMPT,
        MERCHANT_PROMPT,
    )
    from prompt_world import prompts
    from session_data import CompanionState
    from system_prompts import build_system_prompt

    setup_companion_profiles_config_fixture()
    profiles = load_fixture_config()
    result = {
        "mode/BLACKSMITH_PROMPT": BLACKSMITH_PROMPT,
        "mode/BLACKSMITH_SYSTEM_PROMPT": prompts().blacksmith,
        "mode/DISPATCH_MODE_PROMPT": DISPATCH_MODE_PROMPT,
        "mode/DISPATCH_SYSTEM_PROMPT": prompts().dispatch,
        "mode/MERCHANT_PROMPT": MERCHANT_PROMPT,
        "mode/MERCHANT_SYSTEM_PROMPT": prompts().merchant,
    }
    for companion_id, profile in sorted(profiles.items()):
        companion = CompanionState(companion_id, profile.name)
        result[f"companion/{companion_id}/non_verbal_note"] = _non_verbal_note(profile.name)
        for level in (1, 20):
            result[f"companion/{companion_id}/prompt/{level}"] = build_companion_prompt(companion_id, level)
        cue = build_companion_cue(companion, "waits by the gate.", "curious")
        result[f"companion/{companion_id}/cue"] = cue
        result[f"companion/{companion_id}/voice"] = companion_voice_directive(companion)
        result[f"companion/{companion_id}/is_cue/match"] = str(is_companion_cue(cue, companion))
        result[f"companion/{companion_id}/is_cue/miss"] = str(is_companion_cue("No companion speaks here.", companion))

    companion_id = party_companion()
    companion_name = profiles[companion_id].name
    regions = (
        ("city", town_location()),
        ("wilderness", selected_combat_world("fixture_wood", "greyvale_crossroads")),
        ("dungeon", selected_combat_world("fixture_cave", "hollow_crypt_entrance")),
    )
    for region, location in regions:
        for presence in ("absent", "present", "away"):
            companion = (
                None
                if presence == "absent"
                else CompanionState(companion_id, companion_name, 20, presence == "present")
            )
            result[f"system/{region}/{presence}"] = build_system_prompt(location, companion)

    for region, location in regions:
        agent = ExplorationAgent(
            initial_location=location,
            companion=CompanionState(companion_id, companion_name, 20),
            region_type=region,
        )
        result[f"agent/exploration/{region}"] = text_instructions(agent)
    for name, cls in (
        ("combat", CombatAgent),
        ("dispatch", DispatchAgent),
        ("blacksmith", BlacksmithAgent),
        ("merchant", MerchantAgent),
        ("creation", CreationAgent),
    ):
        result[f"agent/{name}"] = text_instructions(cls())
    opening = authored_opening()
    last_beat = opening["guided"]["beats"][-1]["id"]
    result["agent/guided_scene"] = text_instructions(GuidedSceneAgent(opening, last_beat, companion_id=companion_id))
    return result
