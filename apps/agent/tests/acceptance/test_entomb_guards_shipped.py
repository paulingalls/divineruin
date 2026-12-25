# proof-family: combat
"""Authored rules exercised by the slippery restrain harness."""

import pytest
from acceptance.test_slippery_restrain import Fight, no_slippery_without_imposed_restraint_and_reaction
from acceptance.test_slippery_restrain import fight as fight
from acceptance.test_slippery_restrain import mock_combat_agent_factory as mock_combat_agent_factory

pytestmark = pytest.mark.pack_acceptance


@pytest.mark.parametrize(
    "fight,face,protection,condition",
    [
        pytest.param(("rogue", "Entomb"), 20, None, None, id="save"),
        pytest.param(("rogue", "Entomb"), 1, "immune", None, id="immune"),
        pytest.param(("rogue", "Entomb"), 1, "spent", "restrained", id="already-reacted"),
    ],
    indirect=["fight"],
)
async def test_no_slippery_without_imposed_restraint_and_reaction(
    fight: Fight, face: int, protection: str | None, condition: str | None
) -> None:
    await no_slippery_without_imposed_restraint_and_reaction(fight, face, protection, condition)
