"""Test fixture for the racial Resonance bonus table config.

Loads racial_resonance_bonuses.json and populates racial_resonance._bonuses
before each test, so tests see the same per-race modifier table as production without
running the async DB loader. Mirrors tests/spells_config_fixture.py.
"""

import json
from copy import deepcopy
from functools import cache

from pack_files import pack_file

from racial_resonance import RacialResonance, parse_racial_resonance_row, set_racial_bonuses

_CONTENT_PATH = pack_file("racial_resonance_bonuses.json")


@cache
def _load_fixture_config() -> dict[str, RacialResonance]:
    """Read racial_resonance_bonuses.json and return the typed bonus dict."""
    raw = json.loads(_CONTENT_PATH.read_text())
    return {entry["id"]: parse_racial_resonance_row(entry["id"], entry) for entry in raw}


def setup_racial_resonance_config_fixture() -> None:
    """Populate racial_resonance._bonuses from the content JSON, mirroring the production loader."""
    set_racial_bonuses(deepcopy(_load_fixture_config()))
