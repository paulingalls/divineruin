"""Render the authored objectives and the companion meeting's voice instructions."""

from companion_profiles import get_companion_profile
from system_prompts import voice_style_prompt


def _meeting(companion_id: str | None, unassigned: str) -> str:
    if companion_id is None:
        return f"{unassigned}\nKeep the unnamed companion in the scene without giving them an identity."
    companion = get_companion_profile(companion_id)
    appearance = companion.appearance or "unremarkable at a glance"
    if companion.non_verbal:
        voice = (
            f"{companion.name} does not speak. Narrate their movement, attention, and sounds. "
            "Never use a voice tag or spoken line for them. Reveal their name another way."
        )
    else:
        voice = (
            f'{companion.name} introduces themselves briefly using [{companion.voice_id}, <emotion>]: "line". '
            f"Speech style: {companion.speech_style}"
        )
    return (
        f"{companion.onboarding_meeting}\nThe companion is {companion.name} — {appearance}. "
        f"Let the meeting reveal their name.\n{voice}"
    )


def build_guided_scene_instructions(
    scene: dict, beat_id: str, companion_id: str | None, *, companion_joined: bool | None = None
) -> str:
    guided = scene["guided"]
    objectives = "\n\n".join(
        f"### {beat['heading']} ({beat['id']})\n{beat['description']}\n"
        f"**Complete when:** {beat['completion_condition']}"
        for beat in guided["beats"]
    )
    body = (
        f"{voice_style_prompt()}\n\n{scene['instructions']}\n\n"
        "Respond naturally to the player's questions and actions using the location's scene context. "
        "Call advance_guided_beat when the current objective is complete. "
        "Its result names the next objective. On return, pick up the saved objective where the player left off. "
        "The preceding objectives and answers are settled. When a companion choice has already been made, "
        "continue the agreed journey or solitude. Keep any earlier departure in the past and respond to "
        "the player's next action in their present surroundings. "
        "Keep descriptions to 2-3 sentences and NPC speech to 1-2 sentences.\n\n"
        f"{guided['rules']}\n\n## Beat Sequence\n\n{objectives}"
    )
    meeting = next((beat for beat in guided["beats"] if beat.get("kind") == "companion_meeting"), None)
    if meeting:
        body += (
            f"\n\n## Meeting instructions for {meeting['id']}\n"
            'Use companion_choice="accept" for yes, "soft" for "not right now", or '
            '"hard" for "leave me alone". Ask aloud if the answer is unclear. '
            "On refusal, narrate the departure gracefully once and continue with the player alone.\n"
            + _meeting(companion_id, guided.get("unassigned_meeting", "Introduce an unnamed companion."))
        )
    state = f"You started at {beat_id}. Follow the latest advance result."
    if companion_joined is not None:
        state += (
            " The player accepted the companion. They are traveling together."
            if companion_joined
            else " The player declined the companion and is continuing alone."
        )
    return f"{body}\n\n## Current State\n{state}"
