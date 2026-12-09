"""Test fixture for spell catalog config.

Loads spells.json and populates spells._spells before each test, so tests
see the same elective spell catalog as production without running the async DB
loader. Mirrors tests/archetype_abilities_config_fixture.py.
"""

import json
from copy import deepcopy
from functools import cache
from pathlib import Path

from pack_files import pack_file

from spells import Spell, parse_spell_row, set_spells


@cache
def _load_fixture_config(path: Path) -> dict[str, Spell]:
    """Read spells.json and return the typed spell dict."""
    raw = json.loads(path.read_text())
    return {entry["id"]: parse_spell_row(entry["id"], entry) for entry in raw}


def setup_spells_config_fixture() -> None:
    """Populate spells._spells from the content JSON, mirroring the production loader."""
    set_spells(deepcopy(_load_fixture_config(pack_file("spells.json"))))
