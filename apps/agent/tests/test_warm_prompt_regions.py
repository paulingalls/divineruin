from unittest.mock import AsyncMock, patch

import pytest
from prompt_fixtures import SAMPLE_LOCATION, SAMPLE_NPC_RAW, SAMPLE_QUEST, sample_combat_state

from warm_prompts import build_full_prompt, build_warm_layer, format_combat_hot_line


@pytest.fixture(autouse=True)
def location_catalog():
    with patch("db_content_queries.get_all_locations", new_callable=AsyncMock, return_value={}):
        yield


class TestRegionTypeWarmLayer:
    @patch(
        "db_relationship_queries.get_npc_dispositions",
        new_callable=AsyncMock,
        return_value={"guildmaster_torin": "friendly"},
    )
    @patch("db_queries.get_npcs_at_location", new_callable=AsyncMock)
    @patch("db_content_queries.get_location", new_callable=AsyncMock)
    async def test_city_warm_layer_includes_npcs(self, mock_loc, mock_npcs, mock_disp):
        city_loc = {**SAMPLE_LOCATION, "region_type": "city"}
        mock_loc.return_value = city_loc
        mock_npcs.return_value = [SAMPLE_NPC_RAW]
        result = await build_warm_layer(
            "accord_guild_hall",
            "p1",
            "dusk",
            quests=[SAMPLE_QUEST],
            location=city_loc,
            npcs_raw=[SAMPLE_NPC_RAW],
        )
        assert "address:" in result

    @patch("db_relationship_queries.get_npc_dispositions", new_callable=AsyncMock, return_value={})
    @patch("db_queries.get_npcs_at_location", new_callable=AsyncMock, return_value=[])
    @patch("db_content_queries.get_location", new_callable=AsyncMock)
    async def test_wilderness_warm_layer_omits_npcs(self, mock_loc, mock_npcs, mock_disp):
        wild_loc = {**SAMPLE_LOCATION, "region_type": "wilderness"}
        mock_loc.return_value = wild_loc
        result = await build_warm_layer(
            "greyvale_south_road",
            "p1",
            "dusk",
            quests=[],
            location=wild_loc,
            npcs_raw=[SAMPLE_NPC_RAW],
        )
        assert "address:" not in result

    @patch("db_relationship_queries.get_npc_dispositions", new_callable=AsyncMock, return_value={})
    @patch("db_queries.get_npcs_at_location", new_callable=AsyncMock, return_value=[])
    @patch("db_content_queries.get_location", new_callable=AsyncMock)
    async def test_dungeon_warm_layer_omits_npcs(self, mock_loc, mock_npcs, mock_disp):
        dungeon_loc = {**SAMPLE_LOCATION, "region_type": "dungeon"}
        mock_loc.return_value = dungeon_loc
        result = await build_warm_layer(
            "greyvale_ruins_entrance",
            "p1",
            "dusk",
            quests=[],
            location=dungeon_loc,
            npcs_raw=[SAMPLE_NPC_RAW],
        )
        assert "address:" not in result

    @patch("db_relationship_queries.get_npc_dispositions", new_callable=AsyncMock, return_value={})
    @patch("db_queries.get_npcs_at_location", new_callable=AsyncMock, return_value=[])
    @patch("db_content_queries.get_location", new_callable=AsyncMock)
    async def test_dungeon_warm_layer_includes_corruption(self, mock_loc, mock_npcs, mock_disp):
        dungeon_loc = {**SAMPLE_LOCATION, "region_type": "dungeon"}
        mock_loc.return_value = dungeon_loc
        result = await build_warm_layer(
            "greyvale_ruins_inner",
            "p1",
            "dusk",
            quests=[],
            location=dungeon_loc,
            npcs_raw=[],
            corruption_level=2,
        )
        assert "HOLLOW CORRUPTION" in result


class TestBuildFullPrompt:
    def test_combines_layers(self):
        result = build_full_prompt("STATIC", "WARM")
        assert "STATIC" in result
        assert "WARM" in result
        assert "---" in result

    def test_empty_warm_layer(self):
        result = build_full_prompt("STATIC", "")
        assert result == "STATIC"


class TestCombatHotLine:
    def test_renders_round_and_each_participant_status(self):
        line = format_combat_hot_line(sample_combat_state(round_number=2, hp_current=8))
        assert line == "[COMBAT Round 2: Kael(healthy), Grosh(bloodied)]"

    def test_fallen_participant_reads_as_fallen(self):
        line = format_combat_hot_line(sample_combat_state(hp_current=0, is_fallen=True))
        assert line is not None
        assert "Grosh(fallen)" in line

    def test_none_when_not_in_combat(self):
        assert format_combat_hot_line(None) is None
