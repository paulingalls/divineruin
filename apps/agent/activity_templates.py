"""NPC context data for async activity narration prompts.

Crafting/training personas derive from the canonical NPC record (npcs.get_npc_sync)
via _npc_persona — no duplicated literals (story-004 shim consolidation). Companion
errand context stays inline instead: companions are a separate entity and NONE of the
four is an npcs.json row (tests/test_content_validation.py asserts that), so
_npc_persona has nothing to derive from.
"""

from companion_profiles import get_companion_profile
from npcs import get_npc_sync

# Companion errand context
COMPANION_CONTEXT = {
    "companion_kael": {
        "name": "Kael",
        "personality": "steady, practical, quietly haunted, dry humor when relaxed",
        "speech_style": "measured and deliberate, short sentences when tense, warmer when relaxed",
        "voice_id": "COMPANION_KAEL",
        "errand_frames": {
            "scout": "Kael moves through the area with the quiet efficiency of a former caravan guard, eyes tracking every shadow.",
            "social": "Kael settles into a corner, listening more than talking, picking up threads of conversation.",
            "acquire": "Kael browses the stalls with a practiced eye, weighing value against need.",
            "relationship": "Kael takes the time to simply be present, sharing stories over a drink.",
        },
    },
    "companion_lira": {
        "name": "Lira",
        "personality": "brilliant, curious, socially cautious, excited by discovery",
        "speech_style": "precise and rapid when discussing findings, halting in casual talk",
        "voice_id": "COMPANION_LIRA",
        "errand_frames": {
            "scout": "Lira surveys the area methodically, pausing to examine anything that glows, hums, or feels wrong.",
            "social": "Lira listens carefully, asking pointed questions that make people reveal more than they intended.",
            "acquire": "Lira checks every vendor for arcane reagents and forgotten texts, ignoring mundane stock entirely.",
            "relationship": "Lira brings a small gift — a pressed flower or a copied passage — and asks earnest questions.",
        },
    },
    "companion_tam": {
        "name": "Tam",
        "personality": "energetic, impulsive, warm-hearted, easily distracted",
        "speech_style": "fast and enthusiastic, jumps between topics, speaks with hands",
        "voice_id": "COMPANION_TAM",
        "errand_frames": {
            "scout": "Tam covers ground fast, climbing anything climbable and poking into places others would avoid.",
            "social": "Tam charms their way into conversations easily, though sometimes says the wrong thing at the wrong time.",
            "acquire": "Tam knows every back trail and hidden grove, but gets lost in cities and comes back with the wrong thing.",
            "relationship": "Tam shows up with food, sits too close, and talks until the other person can't help but laugh.",
        },
    },
    "companion_sable": {
        "name": "Sable",
        "personality": "alert, protective, primal intelligence, distrustful of strangers",
        "speech_style": "communicates through body language, growls, and pointed looks",
        "voice_id": "COMPANION_SABLE",
        "errand_frames": {
            "scout": "Sable moves low through the underbrush, nose to the ground, ears tracking every sound.",
            "acquire": "Sable follows scent trails to find natural materials — herbs, bones, mineral deposits.",
        },
    },
}

# Narration prompt templates per activity type.
# Structure (segments, emotions) is enforced by the tool schema, not the prompt.
NARRATION_PROMPTS = {
    "purification": """Narrate the Artificer's completed purification of {quantity} tainted {source_item_id}.
Use DM_NARRATOR only. Describe the fading taint through sound and smell in 60-120 words.
The clean units are already in inventory; collection only acknowledges the work.
""",
    "crafting": """You are {npc_name}, {npc_role} in the world of Divine Ruin.
Personality: {npc_personality}
Speech style: {npc_speech_style}

The player attempted to craft: {recipe_name}
Outcome: {tier} (roll: {roll}, DC: {dc})
{recipe_cue}
{quality_note}{crafting_synergy}

Write a short narration (60-120 words) of this crafting outcome.
Include sensory details — the sound of the hammer, the smell of hot metal, the feel of the work.
End with the decision point the player must make.

Decision options:
{decision_options}

Use DM_NARRATOR for narration and {voice_id} for {npc_name}'s dialogue.
Keep it concise and in-character.""",
    "training": """You are {mentor_name}, training mentor in the world of Divine Ruin.
Personality: {mentor_personality}
Speech style: {mentor_speech_style}

The player trained: {training_stat}{skill_note}
Outcome: {tier} (roll: {roll}, DC: {dc})
Stat gains: {stat_gains}
{cultural_attribution_line}
Write a short narration (60-120 words) of this training session.
Include physical sensory details — sweat, exertion, the moment of clarity or frustration.
End with the decision point.

Decision options:
{decision_options}

Use DM_NARRATOR for narration and {voice_id} for {mentor_name}'s dialogue.
Keep it concise and in-character.""",
    "training_completion": """You are {mentor_name}, training mentor in the world of Divine Ruin.
Personality: {mentor_personality}
Speech style: {mentor_speech_style}

The player completed training: {training_stat}{skill_note}
Outcome tier: {tier} (DC: {dc})
Stat gains: {stat_gains}
{cultural_attribution_line}{replacement_line}
Write a short narration (60-120 words) of the training conclusion.
Include physical sensory details — sweat, exertion, the moment of clarity or frustration.
Describe the outcome: breakthrough means real progress was made, plateau means steady effort with no leap forward.
{advancement_line}
Use DM_NARRATOR for narration and {voice_id} for {mentor_name}'s dialogue.
Keep it concise and in-character.""",
    "companion_errand": """You are narrating {companion_name}'s return from an errand in the world of Divine Ruin.
Companion personality: {companion_personality}
Speech style: {companion_speech_style}
Errand frame: {errand_frame}

Errand type: {errand_type} at {destination}
Outcome: {tier}
Information gained: {information}
{risk_line}
Write a short narration (60-120 words) of {companion_name} returning and reporting.
Include details of what they saw, heard, or found. Stay in character.
End with the decision point.

Decision options:
{decision_options}

{voice_instruction}
Keep it concise and in-character.""",
}


def _npc_persona(npc: dict) -> dict:
    """Adapt a content NPC record to the persona shape the narration templates expect.

    Bridges personality (list[str] in the expanded schema) to the comma-joined string
    the prompt renders, and surfaces name/role/speech_style/voice_id.
    """
    return {
        "name": npc["name"],
        "role": npc.get("role", ""),
        "personality": ", ".join(npc["personality"]),
        "speech_style": npc["speech_style"],
        "voice_id": npc["voice_id"],
    }


def _resolve_persona(npc_id: str, fallback_id: str) -> dict:
    """Resolve an NPC persona from the canonical catalog, falling back to fallback_id
    for an unknown id. Raises if the catalog isn't loaded (load_npcs() at startup)."""
    npc = get_npc_sync(npc_id) or get_npc_sync(fallback_id)
    if npc is None:
        raise RuntimeError(f"NPC catalog not loaded — {fallback_id!r} missing (call load_npcs() at startup)")
    return _npc_persona(npc)


def get_crafting_npc(npc_id: str) -> dict:
    """Crafting-NPC persona derived from the canonical NPC record (falls back to grimjaw)."""
    return _resolve_persona(npc_id, "grimjaw_blacksmith")


def get_training_mentor(mentor_id: str) -> dict:
    """Training-mentor persona derived from the canonical NPC record (falls back to torin)."""
    return _resolve_persona(mentor_id, "guildmaster_torin")


def get_companion_context(companion_id: str) -> dict:
    """Resolve a narration persona from the selected companion catalog."""
    if companion_id in COMPANION_CONTEXT:
        return COMPANION_CONTEXT[companion_id]
    try:
        profile = get_companion_profile(companion_id)
    except ValueError as error:
        raise ValueError(f"unknown companion {companion_id!r}") from error
    return {
        "name": profile.name,
        "personality": ", ".join(profile.personality),
        "speech_style": profile.speech_style,
        "voice_id": profile.voice_id,
    }


def _format_recipe_cue(ctx: dict) -> str:
    """Render the per-recipe band cue (narration_cues[band]) for the narration prompt.

    The base sensory description of THIS recipe's outcome at the resolved band (decision
    crafting-narration-ssot), complementary to the per-category quality note. Empty when
    the recipe omits the resolved band (exceptional/partial are optional).
    """
    cue = ctx.get("recipe_cue")
    return f"The result: {cue}" if cue else ""


def _format_cultural_attribution(ctx: dict) -> str:
    """Render the mentor-variant cultural-attribution line for the training narration prompt.

    Present only for mentor-variant training (cultural_attribution in the activity data, M9
    story-003); empty for stat/skill training so those prompts are byte-unchanged. Tells the DM
    to voice the technique's cultural lineage when narrating the variant (AC4).
    """
    attribution = ctx.get("cultural_attribution")
    return f"This technique is a {attribution} — let its cultural lineage colour the telling.\n" if attribution else ""


def _format_replacement_notice(ctx: dict) -> str:
    """Render the variant-replacement line for the training-completion prompt.

    Present only when a newly-trained variant supplants a prior active variant on the same
    technique (concern 25b663d3e245); empty otherwise. Tells the DM to voice the swap so the
    player learns their form changed — audio-first, never a silent state change.
    """
    replaced = ctx.get("replaced_cultural_attribution")
    return (
        f"This new form supplants the {replaced} they had been practising — make the shift felt.\n" if replaced else ""
    )


def _format_quality_note(ctx: dict) -> str:
    bonus = ctx.get("bonus_property")
    if bonus:
        if ctx.get("craft_blessing") is not None:
            return (
                f"Name Aelora's Craft Blessing as the source of this property — {bonus['name']}: {bonus['description']}"
            )
        return f"Exceptional touch — {bonus['name']}: {bonus['description']}"
    flaw = ctx.get("flaw")
    if flaw:
        return f"A flaw mars it — {flaw['name']}: {flaw['description']}"
    return ""


def build_narration_prompt(activity_type: str, outcome: dict) -> tuple[str, list[str]]:
    """Build a narration prompt and return (prompt, npc_voice_ids).

    The voice IDs are used to constrain the tool schema's character enum.
    """
    template = NARRATION_PROMPTS[activity_type]
    ctx = outcome.get("narrative_context", {})
    decisions = outcome.get("decision_options", [])
    decision_text = "\n".join(f"- {d['label']}" for d in decisions)

    if activity_type == "purification":
        return template.format(**ctx), []
    if activity_type == "crafting":
        npc = get_crafting_npc(ctx.get("npc_id", "grimjaw_blacksmith"))
        common_bond = ctx.get("common_bond")
        crafting_synergy = (
            f"\nName {common_bond['name']} as the source of the +{common_bond['bonus']} on the crafting check."
            if common_bond is not None
            else ""
        )
        prompt = template.format(
            npc_name=npc["name"],
            npc_role=npc["role"],
            npc_personality=npc["personality"],
            npc_speech_style=npc["speech_style"],
            voice_id=npc["voice_id"],
            recipe_name=ctx.get("recipe_name", "unknown item"),
            tier=ctx.get("tier", "unknown"),
            roll=ctx.get("roll", "?"),
            dc=ctx.get("dc", "?"),
            recipe_cue=_format_recipe_cue(ctx),
            quality_note=_format_quality_note(ctx),
            crafting_synergy=crafting_synergy,
            decision_options=decision_text,
        )
        return prompt, [npc["voice_id"]]

    elif activity_type in ("training", "training_completion"):
        mentor = get_training_mentor(ctx.get("mentor_id", "guildmaster_torin"))
        skill_note = f" (skill: {ctx['training_skill']})" if ctx.get("training_skill") else ""
        format_args: dict = {
            "mentor_name": mentor["name"],
            "mentor_personality": mentor["personality"],
            "mentor_speech_style": mentor["speech_style"],
            "voice_id": mentor["voice_id"],
            "training_stat": ctx.get("training_stat", "unknown"),
            "skill_note": skill_note,
            "tier": ctx.get("tier", "unknown"),
            "stat_gains": outcome.get("stat_gains", {}),
            "dc": ctx.get("dc", "?"),
            "cultural_attribution_line": _format_cultural_attribution(ctx),
            "replacement_line": _format_replacement_notice(ctx),
        }
        if activity_type == "training":
            format_args["roll"] = ctx.get("roll", "?")
            format_args["decision_options"] = decision_text
        else:
            stat_gains = outcome.get("stat_gains", {})
            if stat_gains.get("skill_advanced"):
                format_args["advancement_line"] = (
                    f"The player's skill advanced to {stat_gains['new_tier']}! Make this feel momentous.\n"
                )
            else:
                format_args["advancement_line"] = ""
        prompt = template.format(**format_args)
        return prompt, [mentor["voice_id"]]

    else:  # companion_errand
        companion_id = ctx["companion_id"]
        companion = get_companion_context(companion_id)
        # A non-verbal companion (Sable) has a REGISTERED voice id, so both the instruction and
        # the tool's character enum have to withhold it — otherwise the DM voices a companion
        # whose whole design is silence.
        non_verbal = get_companion_profile(companion_id).non_verbal
        errand_type = ctx.get("errand_type", "scout")
        errand_frame = companion.get("errand_frames", {}).get(errand_type, "")
        risk = ctx.get("risk_outcome", "none")
        risk_line = "Companion was injured during the errand.\n" if risk == "injured" else ""
        if risk == "emergency":
            risk_line = "Companion ran into serious trouble and needs rescue.\n"
        prompt = template.format(
            companion_name=companion["name"],
            companion_personality=companion["personality"],
            companion_speech_style=companion["speech_style"],
            voice_instruction=(
                f"Use DM_NARRATOR throughout: {companion['name']} is non-verbal. Narrate the "
                "vocalizations, posture and movement; never write dialogue."
                if non_verbal
                else f"Use DM_NARRATOR for narration and {companion['voice_id']} for {companion['name']}'s dialogue."
            ),
            errand_frame=errand_frame,
            errand_type=errand_type,
            destination=ctx.get("destination", "unknown"),
            tier=ctx.get("tier", "unknown"),
            information=outcome.get("information_gained", []),
            risk_line=risk_line,
            decision_options=decision_text,
        )
        return prompt, [] if non_verbal else [companion["voice_id"]]
