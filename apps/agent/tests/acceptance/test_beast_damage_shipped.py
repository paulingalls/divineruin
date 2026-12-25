# proof-family: combat
"""Authored rules exercised by the wild shape hp harness."""

import pytest
from acceptance.gnasher_harness import GnasherHarness
from acceptance.test_wild_shape_hp import concentration_uses_landed_amount, guardian_intercepts_away_from_beast
from acceptance.test_wild_shape_hp import fight as fight
from acceptance.test_wild_shape_hp import mock_combat_agent_factory as mock_combat_agent_factory

pytestmark = pytest.mark.pack_acceptance


@pytest.mark.parametrize(
    ("fight", "hold_save"),
    [
        ("phase:intercept", True),
    ],
    indirect=["fight"],
)
async def test_guardian_intercepts_away_from_beast(
    fight: GnasherHarness, monkeypatch: pytest.MonkeyPatch, hold_save: bool
) -> None:
    await guardian_intercepts_away_from_beast(fight, monkeypatch, hold_save)


@pytest.mark.parametrize(
    "fight",
    [
        "phase:bear",
    ],
    indirect=True,
)
async def test_concentration_uses_landed_amount(fight: GnasherHarness, monkeypatch: pytest.MonkeyPatch) -> None:
    await concentration_uses_landed_amount(fight, monkeypatch)
