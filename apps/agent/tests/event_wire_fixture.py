"""Compose the shared wire samples for Python test consumers."""

import json
from copy import deepcopy
from pathlib import Path

FIXTURE_PATH = Path(__file__).resolve().parents[3] / "packages/shared/fixtures/event_wire.json"


def _overlay(base: object, delta: object) -> object:
    if isinstance(base, dict) and isinstance(delta, dict):
        return base | {key: _overlay(base.get(key), value) for key, value in delta.items()}
    return delta


def compose_wire_events() -> dict[str, dict]:
    fixture = json.loads(FIXTURE_PATH.read_text())
    events = fixture["events"]
    base = events["temp_hp_session_clear"]
    for name, delta in fixture["session_init_deltas"].items():
        events[name] = deepcopy(_overlay(base, delta))
    return events
