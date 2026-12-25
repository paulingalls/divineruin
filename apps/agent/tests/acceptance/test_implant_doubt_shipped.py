# proof-family: combat
"""Authored rules exercised by the disruption reactions guards harness."""

import pytest
from acceptance.test_disruption_reactions_guards import implant_doubt_keeps_miss
from acceptance.test_disruption_reactions_guards import mock_combat_agent_factory as mock_combat_agent_factory

pytestmark = pytest.mark.pack_acceptance


@pytest.mark.parametrize(
    "route",
    [
        "reload",
    ],
)
async def test_implant_doubt_keeps_miss(reset_db_pool, route):
    await implant_doubt_keeps_miss(route)
