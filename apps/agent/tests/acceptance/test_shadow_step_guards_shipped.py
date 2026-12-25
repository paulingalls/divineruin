# proof-family: combat
"""Authored rules exercised by the shadow step guards harness."""

import pytest
from acceptance.gnasher_harness import GnasherHarness
from acceptance.test_shadow_step_guards import mock_combat_agent_factory as mock_combat_agent_factory
from acceptance.test_shadow_step_guards import (
    queued_step_rechecks_the_battlefield,
    refused_declarations_leave_the_snapshot_unchanged,
)
from acceptance.test_shadow_step_guards import shadow_fight as shadow_fight

pytestmark = pytest.mark.pack_acceptance


@pytest.mark.parametrize(
    "case,reason",
    [
        ("outside_chamber", "cover"),
        ("blocked", "blocked by Architect"),
        ("pit", "Climb out of the pit"),
    ],
)
async def test_refused_declarations_leave_the_snapshot_unchanged(
    shadow_fight: GnasherHarness, case: str, reason: str
) -> None:
    await refused_declarations_leave_the_snapshot_unchanged(shadow_fight, case, reason)


@pytest.mark.parametrize(
    "change,reason",
    [
        ("raised", "blocked by Architect"),
        ("pit", "Climb out of the pit"),
    ],
)
async def test_queued_step_rechecks_the_battlefield(
    shadow_fight: GnasherHarness, change: str, reason: str, rolls
) -> None:
    await queued_step_rechecks_the_battlefield(shadow_fight, change, reason, rolls)
