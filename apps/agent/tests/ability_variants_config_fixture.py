"""Install the selected pack's ability variant catalog.

Loads mentor_variants.json into ability_variants._ability_variants so tests see the
production catalog without running the async DB loader. The guarded
load_ability_variants() sees is_loaded() return True and skips the fetch.
"""

import json

from pack_files import pack_file

from ability_variants import parse_ability_variant_row, set_ability_variants


def load_fixture_config() -> dict:
    """Read mentor_variants.json and return the typed variant dict."""
    raw = json.loads(pack_file("mentor_variants.json").read_text())
    return {entry["id"]: parse_ability_variant_row(entry["id"], entry) for entry in raw}


def setup_ability_variants_config_fixture() -> None:
    """Install typed variants for tests that never call the database loader."""
    set_ability_variants(load_fixture_config())
