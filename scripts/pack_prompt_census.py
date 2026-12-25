"""Find authored world identifiers and names in prompt source."""

import argparse
import json
import re
from pathlib import Path

from game_pack import ROOT, pack_file

PROMPT_MODULES = (
    "system_prompts",
    "creation_prompts",
    "mode_prompts",
    "combat_prompts",
    "warm_prompts",
    "guided_scene_prompt",
    "prompt_world",
)

# Engine vocabulary that a pack may also use as a name. The engine owns these terms:
# its own module emits or mechanizes them, so prompt text that names them is not world
# leakage. Each owner must still name the term, or the exemption has outlived its reason.
ENGINE_VOCABULARY = {
    "the still": "still_dwell.py",
    "training hall": "movement_tools.py",
}


def read(filename: str):
    data = json.loads(pack_file(filename).read_text())
    if not data:
        raise ValueError(f"{filename}: empty prompt census input")
    return data


def authored_terms():
    world = read("prompt_world.json")
    for key in ("title", "short_title"):
        yield world[key], f"prompt_world.json: {key}"
    title_parts = world["title"].split(":")
    if len(title_parts) > 1:
        for part in title_parts:
            if term := re.sub(r"^the\s+", "", part.strip(), flags=re.IGNORECASE):
                yield term, "prompt_world.json: title"
    voices = {row["character_id"] for row in read("voice_registry.json")}
    for speaker in sorted(voices):
        yield speaker, f"voice_registry.json: {speaker}"
    for row in read("gods.json"):
        speaker = row["whisper_profile"]["voice_character"]
        if speaker not in voices:
            raise ValueError(f"gods.json: {row['god_id']}: unknown speaker {speaker}")
        for term in (row["name"], row["short_name"]):
            yield term, f"gods.json: {row['god_id']}"
    for filename in ("npcs.json", "companions.json", "locations.json", "regions.json", "quests.json"):
        for row in read(filename):
            yield row["id"], f"{filename}: {row['id']}"
            if filename != "quests.json":
                yield row["name"], f"{filename}: {row['id']}"
            if filename == "npcs.json" and (shorthand := row.get("effect_shorthand")):
                yield shorthand, f"{filename}: {row['id']}"


def matches(path: Path, terms: list[tuple[str, str]]):
    source = path.read_text()
    # Preserve line offsets while treating Python's physical continuation as a separator.
    source = source.replace("\\\n", " \n")
    for term, owner in terms:
        spelling = r"[\s_]+".join(re.escape(part) for part in re.split(r"[\s_]+", term))
        for match in re.finditer(rf"(?<![^\W_]){spelling}(?![^\W_])", source, re.IGNORECASE):
            line = source.count("\n", 0, match.start()) + 1
            yield f"{path.relative_to(ROOT)}:{line}: {term!r} from {owner}"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--expect", type=int, required=True)
    args = parser.parse_args()
    for term, owner in ENGINE_VOCABULARY.items():
        if term.removeprefix("the ") not in (ROOT / "apps/agent" / owner).read_text().lower():
            raise ValueError(f"engine vocabulary {term!r}: {owner} no longer names it")
    terms = [(term, owner) for term, owner in dict.fromkeys(authored_terms()) if term.lower() not in ENGINE_VOCABULARY]
    findings = [match for name in PROMPT_MODULES for match in matches(ROOT / "apps/agent" / f"{name}.py", terms)]
    for finding in findings:
        print(finding)
    print(f"Prompt census: {len(findings)} occurrence(s), expected {args.expect}")
    return int(len(findings) != args.expect)


if __name__ == "__main__":
    raise SystemExit(main())
