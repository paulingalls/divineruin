"""Materialize pack-owned prompt strings once the startup catalogs are admitted."""

from dataclasses import dataclass

from world_schema import validate_world_row

CATALOG_TABLE = "prompt_world"


@dataclass(frozen=True)
class PromptBundle:
    exploration: str
    creation: str
    combat: str
    combat_guidance: str
    dispatch: str
    blacksmith: str
    merchant: str
    onboarding: str
    city_training: str


_bundle: PromptBundle | None = None


def is_loaded() -> bool:
    return _bundle is not None


def prompts() -> PromptBundle:
    if _bundle is None:
        raise RuntimeError("prompt_world catalog is not loaded")
    return _bundle


def install_prompt_world(row: dict[str, str]) -> None:
    from _gods_content import load_gods
    from combat_prompts import render_combat_guidance
    from creation_prompts import render_creation
    from mode_prompts import render_blacksmith, render_dispatch, render_merchant
    from onboarding_prompt import render_onboarding
    from system_prompts import (
        PLAYER_AWARENESS_PROMPT,
        SESSION_ENDING_PROMPT,
        STORY_MOMENT_PROMPT,
        VOICE_ROSTER_MARKER,
        render_combat,
        render_exploration,
        render_navigation,
    )
    from voices import DEFAULT_VOICE, ROLE_VOICE_KEYS, VOICES

    validate_world_row(CATALOG_TABLE, "prompt_world.json", CATALOG_TABLE, row)
    gods = load_gods()
    god_speakers = {god["whisper_profile"]["voice_character"] for god in gods}
    god_tags = ", ".join(f"[{key}, divine]" for key in VOICES if key in god_speakers)
    gifts = (god["layer_1_gift"] for god in gods)
    gift_narration = "".join(
        f'When a damage packet carries gift_triggered: "{gift["name"]}", {gift["damage_packet_narration"]}\n'
        for gift in gifts
        if "damage_packet_narration" in gift
    )
    combat_guidance = render_combat_guidance(row["combat_named_guidance"], gift_narration)
    title = row["title"]
    exploration = (
        render_exploration(title, row["example_beat"], god_tags)
        + PLAYER_AWARENESS_PROMPT
        + render_navigation(row["navigation_exit_example"], row["navigation_blocked_example"], row["travel_example"])
        + STORY_MOMENT_PROMPT
        + SESSION_ENDING_PROMPT
    )

    roster = ", ".join(key for key in VOICES if key != DEFAULT_VOICE and key not in ROLE_VOICE_KEYS)

    def with_roster(prompt: str) -> str:
        return prompt.replace(VOICE_ROSTER_MARKER, roster)

    global _bundle
    _bundle = PromptBundle(
        exploration=with_roster(exploration),
        creation=with_roster(render_creation(title)),
        combat=with_roster(render_combat(title, combat_guidance)),
        combat_guidance=combat_guidance,
        dispatch=with_roster(render_dispatch(title)),
        blacksmith=with_roster(render_blacksmith(title)),
        merchant=with_roster(render_merchant(title)),
        onboarding=with_roster(render_onboarding(row["short_title"])),
        city_training=row["city_training_guidance"],
    )


async def load_prompt_world() -> None:
    from db import fetch_catalog

    if is_loaded():
        return
    rows = await fetch_catalog("SELECT id, data FROM prompt_world")
    if not is_loaded():
        install_prompt_world(rows[CATALOG_TABLE])
