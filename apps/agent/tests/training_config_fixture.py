"""Test fixture for training config.

Loads training_activity_types.json and populates
training_rules._activity_types before each test, so tests see the same data
as production without needing to run the async DB loader.
"""

import json

from pack_files import pack_file

from training_rules import (
    parse_activity_type_row,
    set_training_activity_types,
)

_CONTENT_PATH = pack_file("training_activity_types.json")


def load_fixture_config() -> dict:
    """Read training_activity_types.json and return the typed config dict."""
    raw = json.loads(_CONTENT_PATH.read_text())
    return {entry["id"]: parse_activity_type_row(entry["id"], entry) for entry in raw}


def setup_training_config_fixture() -> None:
    """Populate training_rules._activity_types from the content JSON file, mirroring
    the production loader."""
    set_training_activity_types(load_fixture_config())
