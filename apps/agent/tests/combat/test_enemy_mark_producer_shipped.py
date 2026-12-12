import pytest
from combat.test_enemy_mark_producer import assert_start_combat_hands_each_command_to_the_dm_as_a_mark_action

# The shipped Knight boss encounter produces Command Lesser.
pytestmark = pytest.mark.pack_acceptance


@pytest.mark.asyncio
async def test_start_combat_hands_each_command_to_the_dm_as_a_mark_action(mock_combat_agent_factory):
    await assert_start_combat_hands_each_command_to_the_dm_as_a_mark_action(
        "hollow_knight_boss",
        {"hollowed_knight": [{"name": "Command Lesser", "kind": "command"}]},
    )
