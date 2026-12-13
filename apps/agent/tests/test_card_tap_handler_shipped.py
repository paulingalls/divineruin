import json

import pytest
from archetypes_config_fixture import load_archetype_rows
from pack_files import pack_file

from archetypes import get_archetype_chassis
from card_tap_handler import build_hint_instruction
from creation_deities import DEITIES
from racial_resonance import get_race

# Checks spoken creation hints for the full authored ancestry, archetype, and deity catalogs.
pytestmark = pytest.mark.pack_acceptance


def load_race_rows() -> list[str]:
    return [row["id"] for row in json.loads(pack_file("racial_resonance_bonuses.json").read_text())]


class TestBuildHintInstruction:
    @pytest.mark.parametrize("race_id", list(load_race_rows()))
    def test_all_races_produce_hints(self, race_id: str):
        result = build_hint_instruction(race_id, "race")
        assert result is not None
        assert get_race(race_id).creation_name in result

    @pytest.mark.parametrize("class_id", [row["id"] for row in load_archetype_rows()])
    def test_all_classes_produce_hints(self, class_id: str):
        result = build_hint_instruction(class_id, "class")
        assert result is not None
        assert get_archetype_chassis(class_id).name in result

    @pytest.mark.parametrize("deity_id", [d for d in DEITIES if d != "none"])
    def test_all_deities_produce_hints(self, deity_id: str):
        result = build_hint_instruction(deity_id, "deity")
        assert result is not None
        assert DEITIES[deity_id].name in result
