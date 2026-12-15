"""Install the selected pack's ability variants without a database fetch."""

import json

from pack_files import pack_file

from ability_variants import parse_ability_variant_row, set_ability_variants


def load_fixture_config() -> dict:
    """Read mentor_variants.json and return the typed variant dict."""
    raw = json.loads(pack_file("mentor_variants.json").read_text())
    return {entry["id"]: parse_ability_variant_row(entry["id"], entry) for entry in raw}


def setup_ability_variants_config_fixture() -> None:
    set_ability_variants(load_fixture_config())
