"""Quality bonuses and flaws are narration descriptors, not executable modifiers."""

import json
import random

import pytest
from pack_files import pack_file

import quality_outcomes

# Certifies all authored quality categories and outcomes.
pytestmark = pytest.mark.pack_acceptance

ALL_CATEGORIES = {"weapon", "armor", "consumable", "tool", "enchantment", "ammunition"}

CONTENT_FILE = pack_file("quality_outcomes.json")


class TestContentFile:
    def _load(self) -> list[dict]:
        return json.loads(CONTENT_FILE.read_text())

    def test_all_six_categories_present(self):
        ids = {row["id"] for row in self._load()}
        assert ids == ALL_CATEGORIES

    def test_every_category_parses_and_selects(self):
        rng = random.Random(42)
        for row in self._load():
            parsed = quality_outcomes.parse_quality_outcome_row(row["id"], row)
            bonus = quality_outcomes.apply_quality_outcome("exceptional", parsed, rng=rng)
            flaw = quality_outcomes.apply_quality_outcome("partial", parsed, rng=rng)
            assert bonus in parsed["bonus_properties"]
            assert flaw in parsed["flaws"]
