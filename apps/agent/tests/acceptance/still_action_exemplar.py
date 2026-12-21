"""A shipped action exemplar for fixture pack admission."""

import json
from pathlib import Path


def shipped_rejection() -> dict:
    path = Path(__file__).resolve().parents[4] / "games/divineruin/content/creatures.json"
    rows = json.loads(path.read_text())
    owner = next(row for row in rows if row.get("encounter_family") == "still")
    return next(action for action in owner["actives"] if action.get("kind") == "rejection")
