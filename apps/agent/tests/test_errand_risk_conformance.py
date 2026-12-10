"""Keep authored errand admission and the resolution risk table in agreement."""

import json

import pytest
from pack_files import pack_file

from errand_risk import ERRAND_RISK_TABLE, numeric_to_danger

pytestmark = pytest.mark.pack_acceptance  # Divine Ruin's authored errand templates and Greyvale gap.


def test_blocked_danger_levels_are_exactly_the_absent_risk_cells() -> None:
    templates = json.loads(pack_file("errand_templates.json").read_text())
    assert templates
    assert {row["id"] for row in templates} == {key.split("|")[1] for key in ERRAND_RISK_TABLE}
    for row in templates:
        for level in range(4):
            cell = f"{numeric_to_danger(level)}|{row['id']}"
            assert (cell not in ERRAND_RISK_TABLE) == (level in row["blocked_danger_levels"]), cell


def test_condition_danger_overrides_only_widen_the_known_greyvale_gap() -> None:
    templates = json.loads(pack_file("errand_templates.json").read_text())
    blocked_levels = [row["blocked_danger_levels"] for row in templates]
    gaps = set()
    for location in json.loads(pack_file("locations.json").read_text()):
        top_level = location.get("danger_level", 0)
        for condition in location.get("conditions", {}).values():
            effective = condition.get("danger_level", top_level + condition.get("danger_level_add", 0))
            effective = min(3, max(0, effective))
            if any(effective in blocked and top_level not in blocked for blocked in blocked_levels):
                gaps.add(location["id"])
    # Dispatch uses static danger. Greyvale's corruption-dependent increase is an accepted gap.
    assert gaps == {"greyvale_ruins_entrance"}
