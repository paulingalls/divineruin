# proof-family: catalog-seeding
"""Pack text reaches actual agent instructions through seeded startup."""

import json
from collections.abc import AsyncIterator
from pathlib import Path
from unittest.mock import patch

import pytest
from _prompt_render_fixtures import prompt_baseline_path, render_prompts, text_instructions
from acceptance.first_episode_harness import episode, prepare_persisted_player
from acceptance.pack_recognizers import session_keyterms
from acceptance.test_creature_catalog import seed_content
from db_reset import reset_db_globals
from livekit.agents.llm import FunctionTool, ToolContext
from pack_files import scratch_pack
from sample_fixtures import make_context

import ability_registry
import db
import prompt_world
from blacksmith_agent import BlacksmithAgent
from combat_agent import CombatAgent
from creation_agent import CreationAgent
from creation_tools import push_creation_cards
from dispatch_agent import DispatchAgent
from exploration_agent import ExplorationAgent
from guided_scene_agent import GuidedSceneAgent
from merchant_agent import MerchantAgent
from production_preflight import production_preflight
from session_data import CreationState

# Pins the reviewed shipped prompt render and world/gift content.
pytestmark = pytest.mark.pack_acceptance


@pytest.fixture
async def cold_catalogs(fresh_migrated_db: str, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[None]:
    import _gods_content
    import voices
    from condition_catalog import CONDITION_CATALOG
    from creation_deities import DEITIES
    from god_whisper_data import GOD_WHISPER_PROFILES

    monkeypatch.setenv("DATABASE_URL", fresh_migrated_db)
    monkeypatch.setattr(_gods_content, "_gods", [])
    roles = voices.ROLE_VOICE_KEYS.copy()
    await reset_db_globals()
    with (
        prompt_world.cleared_prompt_world(),
        patch.dict(voices.VOICES, clear=True),
        patch.dict(GOD_WHISPER_PROFILES),
        patch.dict(DEITIES),
        patch.dict(CONDITION_CATALOG),
    ):
        try:
            yield
        finally:
            voices.ROLE_VOICE_KEYS.clear()
            voices.ROLE_VOICE_KEYS.update(roles)
            await db.close_all()


async def test_shipped_pack_preflight_matches_reviewed_render(cold_catalogs) -> None:
    await seed_content.main()
    with patch.object(ability_registry, "_installed", None):
        await production_preflight("agent")
    assert render_prompts() == json.loads(prompt_baseline_path().read_text())


async def test_shipped_session_recognizers_use_seeded_hints(cold_catalogs, monkeypatch: pytest.MonkeyPatch) -> None:
    await seed_content.main()
    with patch.object(ability_registry, "_installed", None):
        await production_preflight("agent")
    keyterms = await session_keyterms(monkeypatch)
    context = make_context()
    context.userdata.creation_state = CreationState()
    offer = json.loads(await push_creation_cards(context, "race"))
    people = {option["name"] for option in offer["options"] if option["id"] != "human"}
    assert people and people <= set(keyterms)


async def test_session_renders_seeded_world_for_every_prompt(
    livekit_server: dict[str, str], cold_catalogs, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pack = scratch_pack(tmp_path, monkeypatch)
    world_path = pack / "prompt_world.json"
    world = json.loads(world_path.read_text())
    for field, value in world.items():
        if isinstance(value, str) and field != "opening_scene_id":
            world[field] = f"Alternate pack {field}"
    world_path.write_text(json.dumps(world))

    scene_path = pack / "scenes.json"
    scenes = json.loads(scene_path.read_text())
    opening = next(row for row in scenes if row["id"] == world["opening_scene_id"])
    opening["instructions"] = world["short_title"]
    scene_path.write_text(json.dumps(scenes))

    gods_path = pack / "gods.json"
    gods = json.loads(gods_path.read_text())
    gift_owner = next(god for god in gods if god["god_id"] == "kaelen")
    gift_owner["whisper_profile"]["voice_character"] = "PACK_DIVINE_SPEAKER"
    gift_owner["layer_1_gift"].update(name="Alternate Resolve", damage_packet_narration="voice the bronze pulse.")
    gods_path.write_text(json.dumps(gods))

    voices_path = pack / "voice_registry.json"
    voices = json.loads(voices_path.read_text())
    tag = next(row for row in voices if row["character_id"] == "GOD_KAELEN")
    tag.update(character_id="PACK_DIVINE_SPEAKER", voice_id="PACK_DIVINE_SPEAKER", prompt_order=999)
    voices_path.write_text(json.dumps(voices))
    god_keys = {god["whisper_profile"]["voice_character"] for god in gods}
    expected_tags = ", ".join(
        f"[{row['character_id']}, divine]"
        for row in sorted(voices, key=lambda row: (row["prompt_order"], row["character_id"]))
        if row["character_id"] in god_keys
    )
    await seed_content.main()

    async with episode(livekit_server, tmp_path) as run:
        creation = run.session.current_agent
        assert isinstance(creation, CreationAgent)
        assert world["title"] in text_instructions(creation)
        assert world["title"] in creation.static_prompt(run.session.userdata)
        initial_bundle = prompt_world.prompts()

    async def already_built() -> None:
        raise AssertionError("A subsequent session tried to reload its static prompts")

    monkeypatch.setattr(prompt_world, "load_prompt_world", already_built)
    async with episode(
        livekit_server, tmp_path, prepare=prepare_persisted_player, initial_agent="ExplorationAgent"
    ) as run:
        assert prompt_world.prompts() is initial_bundle
        sd = run.session.userdata
        combat_agent = CombatAgent()
        exploration_agent = run.session.current_agent
        assert isinstance(exploration_agent, ExplorationAgent)
        for agent in (exploration_agent, combat_agent, DispatchAgent(), BlacksmithAgent(), MerchantAgent()):
            instructions = text_instructions(agent)
            assert world["title"] in instructions
            assert world["title"] in agent.static_prompt(sd)
            assert "<AVAILABLE_CHARACTERS>" not in instructions

        exploration = text_instructions(exploration_agent)
        for field in ("example_beat", "navigation_exit_example", "navigation_blocked_example", "travel_example"):
            assert world[field] in exploration
        dice_instruction = next(line for line in exploration.splitlines() if 'check with kind="dice"' in line)
        (check_tool,) = [
            tool for tool in exploration_agent.tools if isinstance(tool, FunctionTool) and tool.info.name == "check"
        ]
        for vendor in ("openai", "anthropic"):
            [definition] = ToolContext([check_tool]).parse_function_tools(vendor, strict=True)
            schema = json.dumps(definition).lower()
            assert "a narrative-only random moment" in schema
            assert "weather" not in schema
        assert "crowd reactions" in dice_instruction
        assert "weather" not in dice_instruction
        assert "The regional weather reading sets the sky." in exploration
        assert "Weather spells affect the party's surroundings only." in exploration
        tags_heading = "God voice tags use the same ventriloquism format as NPCs:"
        assert exploration.split(tags_heading + "\n")[1].splitlines()[0] == expected_tags
        combat = text_instructions(combat_agent)
        assert 'gift_triggered: "Alternate Resolve", voice the bronze pulse.' in combat
        assert 'gift_triggered: "Iron Resolve"' not in combat
        from guided_scene import opening_scene

        seeded_opening = await opening_scene()
        assert seeded_opening is not None
        onboarding = GuidedSceneAgent(seeded_opening, "companion_meeting")
        assert world["short_title"] in text_instructions(onboarding)
        assert world["short_title"] in onboarding.static_prompt(sd)
