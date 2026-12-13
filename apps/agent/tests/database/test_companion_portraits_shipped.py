"""Shipped companion portrait pairs."""

import json

import pytest
from pack_files import pack_file

from companion_profiles import parse_companion_row

pytestmark = pytest.mark.pack_acceptance  # Certifies the shipped companion portrait catalog.

EXPECTED_PORTRAITS = {
    "companion_kael": ("companion_kael_primary", "companion_kael_alert"),
    "companion_lira": ("companion_lira_primary", "companion_lira_alert"),
    "companion_tam": ("companion_tam_primary", "companion_tam_alert"),
    "companion_sable": ("companion_sable_primary", "companion_sable_alert"),
}


def test_every_authored_companion_parses_its_portrait_pair():
    rows = json.loads(pack_file("companions.json").read_text())
    for row in rows:
        portrait = parse_companion_row(row["id"], row).portrait
        assert portrait is not None
        assert (portrait.primary, portrait.alert) == EXPECTED_PORTRAITS[row["id"]]
