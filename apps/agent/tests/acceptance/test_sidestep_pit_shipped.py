# proof-family: combat
"""Authored rules exercised by the counter reactions guards harness."""

import pytest
from acceptance.test_counter_reactions_guards import mock_combat_agent_factory as mock_combat_agent_factory
from acceptance.test_counter_reactions_guards import sidestep_blocked

pytestmark = pytest.mark.pack_acceptance


@pytest.mark.parametrize(
    ("obstacle", "reason"),
    [
        ("pit", "pit"),
    ],
    ids=["pit"],
)
async def test_sidestep_blocked(reset_db_pool, obstacle, reason):
    await sidestep_blocked(obstacle, reason)
