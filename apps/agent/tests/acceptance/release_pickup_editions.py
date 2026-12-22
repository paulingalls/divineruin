"""Author catalog values that distinguish releases at their consumers."""

import json
from pathlib import Path

from acceptance.release_snapshot_fixtures import replace_row
from acceptance.test_release_snapshot import catalog_edition


def edition(content: Path, label: str, hp: int, focus: int) -> None:
    catalog_edition(content, label, hp=hp, reward=2, durability="standard")
    mage = next(row for row in json.loads((content / "archetypes.json").read_text()) if row["id"] == "mage")
    replace_row(content, "archetypes", "mage", hp={**mage["hp"], "base": hp})
    replace_row(content, "spells", "arcane_bolt", focus_cost=focus)
    recipe = next(row for row in json.loads((content / "recipes.json").read_text()) if row["id"] == "wooden_club")
    replace_row(
        content,
        "recipes",
        "wooden_club",
        name=f"{label} club",
        narration_cues={
            **recipe["narration_cues"],
            "success": f"{label} crafting cue",
        },
    )
    path = content / "prompt_world.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), "title": label}))


def change_creation_race(content: Path) -> None:
    path = content / "creation_offer.json"
    offer = json.loads(path.read_text())
    offer["offers"]["race"].append("korath")
    offer["default_race"] = "korath"
    path.write_text(json.dumps(offer))


def change_training_bonus(content: Path) -> None:
    types = json.loads((content / "training_activity_types.json").read_text())
    skill_practice = next(row for row in types if row["id"] == "skill_practice")
    fundamentals = next(
        option for option in skill_practice["midpoint_decision"]["options"] if option["id"] == "fundamentals"
    )
    fundamentals["micro_bonus"]["counter_bonus"] = 3
    (content / "training_activity_types.json").write_text(json.dumps(types))


def change_divine_voice(content: Path) -> None:
    registry = content / "voice_registry.json"
    voices = json.loads(registry.read_text())
    known = next(row for row in voices if row["character_id"] == "FIXTURE_BRINDLE")
    known.update(character_id="PICKUP_BRINDLE", voice_id="PICKUP_BRINDLE")
    registry.write_text(json.dumps(voices))
    path = content / "gods.json"
    gods = json.loads(path.read_text())
    kaelen = next(row for row in gods if row["god_id"] == "kaelen")
    kaelen["whisper_profile"]["voice_character"] = "PICKUP_BRINDLE"
    path.write_text(json.dumps(gods))


def template_edition(content: Path, label: str, half: int, *, missile_tier: str) -> None:
    replace_row(
        content, "training_programs", "arcane_study", name=f"{label} study", training_activity_type="spell_minor"
    )
    replace_row(
        content,
        "training_activity_types",
        "spell_minor",
        first_half_min_seconds=half,
        first_half_max_seconds=half,
        second_half_min_seconds=half,
        second_half_max_seconds=half,
    )
    replace_row(content, "spells", "arcane_magic_missile", spell_tier=missile_tier)
