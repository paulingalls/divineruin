"""Authored rules exercised by the opportunity strike guards harness."""

import pytest
from acceptance.mawling_harness import MawlingHarness
from acceptance.test_opportunity_strike_guards import coincident_spends_stop_on_fall_and_resume_from_completed_strike
from acceptance.test_opportunity_strike_guards import fight as fight
from acceptance.test_opportunity_strike_guards import mock_combat_agent_factory as mock_combat_agent_factory

pytestmark = pytest.mark.pack_acceptance


@pytest.mark.parametrize("fight", ["party"], indirect=True)
@pytest.mark.parametrize(
    "drop",
    [
        False,
    ],
)
async def test_coincident_spends_stop_on_fall_and_resume_from_completed_strike(
    fight: MawlingHarness, drop: bool
) -> None:
    await coincident_spends_stop_on_fall_and_resume_from_completed_strike(fight, drop)
