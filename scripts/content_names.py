"""Check the pronunciation list against the words players hear."""

import hashlib
import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from game_pack import ROOT

LABEL_FIELDS = (
    ("gods", "god_id", "name"),
    ("npcs", "id", "name"),
    ("companions", "id", "name"),
    ("regions", "id", "name"),
    ("locations", "id", "name"),
    ("factions", "id", "name"),
    ("creatures", "id", "name"),
    ("archetypes", "id", "name"),
    ("racial_resonance_bonuses", "id", "creation_name"),
    ("cultures", "id", "id"),
)
MIN_CLIPS = 6
PASS_RATE = 5 / 6


def needs_scores(pack_dir: Path) -> bool:
    return pack_dir.resolve() == ROOT / "games" / "divineruin"


def score_fingerprint(row: dict) -> str:
    inputs = (row["name"], row.get("ipa"), row["hint"])
    return hashlib.sha256(json.dumps(inputs, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()[:16]


def passes_clip_threshold(hits: int, clips: int) -> bool:
    return clips >= MIN_CLIPS and 0 <= hits <= clips and hits / clips >= PASS_RATE


def passed(row: dict) -> bool:
    return passes_clip_threshold(*row.get("heard", (0, 0))) and row.get("heard_for") == score_fingerprint(row)


def tokens(text: str) -> list[str]:
    return re.findall(r"\w+", re.sub(r"['’]s\b", "", text.casefold()))


def labels(snapshot: dict[str, Any]) -> Iterator[tuple[str, str, str, str]]:
    from world_cultures import culture_name

    for catalog, identity, field in LABEL_FIELDS:
        filename = f"{catalog}.json"
        for row in snapshot[filename]:
            label = row[field]
            if catalog == "cultures":
                label = culture_name(label)
            yield filename, row[identity], field, label
    filename = "settlement_templates.json"
    for row in snapshot[filename]:
        if row["kind"] == "name_pool":
            for field in ("names", "surnames"):
                for index, label in enumerate(row[field]):
                    yield filename, row["id"], f"{field}/{index}", label


def prose(value: Any, key: str = "") -> Iterator[str]:
    if isinstance(value, str) and (key == "name" or " " in value):
        yield value
    elif isinstance(value, dict):
        for field, child in value.items():
            yield from prose(child, field)
    elif isinstance(value, list):
        for child in value:
            yield from prose(child, key)


def check_names(snapshot: dict[str, Any], errors: list[str], missing_evidence: list[str]) -> None:
    filename = "prompt_world.json"
    world = snapshot[filename]
    entries = [(entry["name"], "names") for entry in world["names"]]
    entries += [(word, "plain_words") for word in world["plain_words"]]
    allowed = {word for entry, _ in entries for word in tokens(entry)}
    text_tokens: list[list[str]] = []
    for source, row, field, label in labels(snapshot):
        parts = tokens(label)
        text_tokens.append(parts)
        for word in sorted(set(parts) - allowed):
            errors.append(f"{source}: {row}: /{field}: unlisted word {word!r} in {label!r}")
    for source, payload in snapshot.items():
        if source == filename:
            payload = {key: value for key, value in world.items() if key not in {"names", "plain_words"}}
        text_tokens.extend(tokens(text) for text in prose(payload))
    used = {word for text in text_tokens for word in text}
    for entry, field in entries:
        parts = tokens(entry)
        if len(parts) == 1:
            found = parts[0] in used
        elif parts:
            phrase = " " + " ".join(parts) + " "
            found = any(phrase in (" " + " ".join(text) + " ") for text in text_tokens)
        else:
            found = False
        if not found:
            errors.append(f"{filename}: /{field}: unused entry {entry!r}")
    for index, entry in enumerate(world["names"]):
        location = f"{filename}: /names/{index}/heard: {entry['name']!r}"
        if "heard" not in entry:
            missing_evidence.append(f"{location} has no recognition evidence")
        elif not passes_clip_threshold(*entry["heard"]):
            errors.append(f"{location} fails the recognition pass rule: {entry['heard']}")
        elif not passed(entry):
            missing_evidence.append(f"{location} recognition evidence is stale")
