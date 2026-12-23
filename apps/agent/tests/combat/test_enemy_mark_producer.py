import json
from copy import deepcopy
from unittest.mock import AsyncMock, MagicMock

import pytest
from pack_files import pack_file
from sample_fixtures import catalog_encounters, load_test_creature, make_context

from combat_init import _start_combat_impl
from prompt_world import prompts
from tests.combat.test_start_combat import _COMBAT_FACTION, SAMPLE_PLAYER

_CONTENT = pack_file("")
_ENCOUNTERS = json.loads((_CONTENT / "encounter_templates.json").read_text())
_NPCS = {row["id"]: row for row in json.loads((_CONTENT / "npcs.json").read_text())}


def _encounter(encounter_id: str) -> dict:
    return deepcopy(next(encounter for encounter in _ENCOUNTERS if encounter["id"] == encounter_id))


async def assert_start_combat_hands_each_command_to_the_dm_as_a_mark_action(encounter_id, expected):
    encounter = _encounter(encounter_id)
    mutations = MagicMock(save_combat_state=AsyncMock())
    queries = MagicMock(
        get_player=AsyncMock(return_value=deepcopy(SAMPLE_PLAYER)),
        get_player_faction_reputation=AsyncMock(return_value=0),
        get_player_inventory=AsyncMock(return_value=[]),
        get_npcs_at_location=AsyncMock(return_value=[]),
    )
    content = MagicMock(
        load_creature_enemy=load_test_creature,
        get_location_terrain=AsyncMock(return_value="forest"),
        get_encounter_template=AsyncMock(return_value=encounter),
        get_faction=AsyncMock(return_value=_COMBAT_FACTION),
        get_npc=AsyncMock(side_effect=_NPCS.get),
    )

    raw = await _start_combat_impl(
        make_context(),
        encounter_id,
        encounter["description"],
        mutations=mutations,
        queries=queries,
        relationship_queries=queries,
        content=content,
    )
    assert isinstance(raw, tuple)
    roster = {participant["id"]: participant for participant in json.loads(raw[1])["participants"]}

    produced = next(row for row in catalog_encounters() if row["id"] == encounter_id)
    for enemy in produced["enemies"]:
        actions = [action["name"] for action in enemy["action_pool"]]
        if enemy.get("multiattack_sequence"):
            actions.append(enemy["multiattack_sequence"]["name"])
        assert roster[enemy["id"]]["actions"] == actions
        assert roster[enemy["id"]]["mark_actions"] == expected.get(enemy["id"], [])
    assert roster["player_1"]["mark_actions"] == []


def test_combat_prompt_explains_command_mark_targets():
    assert "Combatants[].mark_actions" in prompts().combat_guidance
    assert "kind `command`" in prompts().combat_guidance
    assert "target_id" in prompts().combat_guidance and "focus" in prompts().combat_guidance


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("encounter_id", "expected"),
    [
        ("bandit_ambush", {}),
        (
            "ashmark_patrol",
            {
                "ashmark_sergeant": [
                    {"name": "Rally", "kind": "command"},
                    {"name": "Accusation", "kind": "accusation"},
                ]
            },
        ),
        (
            "cult_cell",
            {
                "cult_fanatic_1": [{"name": "Bless", "kind": "command"}],
            },
        ),
        (
            "fixture_corrupted_quay",
            {"hollowed_knight": [{"name": "Command Lesser", "kind": "command"}]},
        ),
    ],
)
async def test_start_combat_hands_each_command_to_the_dm_as_a_mark_action(
    mock_combat_agent_factory, encounter_id, expected
):
    await assert_start_combat_hands_each_command_to_the_dm_as_a_mark_action(encounter_id, expected)
