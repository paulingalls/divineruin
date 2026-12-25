# proof-family: combat
"""Authored rules exercised by the shadow step harness."""

import pytest
from acceptance.gnasher_harness import GnasherHarness
from acceptance.test_shadow_step import mock_combat_agent_factory as mock_combat_agent_factory
from acceptance.test_shadow_step import shadow_fight as shadow_fight
from acceptance.test_shadow_step import step_commits_and_survives_reconnect

pytestmark = pytest.mark.pack_acceptance


@pytest.mark.parametrize(
    "cover",
    [
        "chamber",
    ],
)
async def test_step_commits_and_survives_reconnect(shadow_fight: GnasherHarness, cover: str) -> None:
    await step_commits_and_survives_reconnect(shadow_fight, cover)
