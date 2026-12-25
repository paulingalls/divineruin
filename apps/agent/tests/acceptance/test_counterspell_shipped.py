# proof-family: combat
"""Counterspell resumes a Fate-held enemy action."""

import pytest
from acceptance.test_spell_counterspell import counterspell
from acceptance.test_spell_counterspell import mock_combat_agent_factory as mock_combat_agent_factory

pytestmark = pytest.mark.pack_acceptance


@pytest.mark.parametrize("case", [pytest.param(dict(face=9, wins=False, fate=True), id="enemy_fate_resume")])
async def test_counterspell(reset_db_pool, case: dict, rolls) -> None:
    await counterspell(case, rolls)
