"""Complete recap payload for tests that stub summary generation."""

import json
from pathlib import Path


def recap(summary: str) -> dict:
    path = Path(__file__).resolve().parents[3] / "packages/shared/fixtures/event_wire.json"
    fixture = json.loads(path.read_text())["events"]["session_end_guest"]
    payload = {key: value for key, value in fixture.items() if key not in {"type", "player_id"}}
    return {**payload, "summary": summary}
