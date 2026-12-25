# proof-family: combat
"""Authored rules exercised by the spell shield of faith harness."""

import pytest
from acceptance._spell_shield_of_faith_fixtures import faith_refuses_excluded_targets
from acceptance.test_spell_shield_of_faith import (
    departure_preserves_the_original_attack,
    faith_changes_the_hit_and_expires,
)
from acceptance.test_spell_shield_of_faith import mock_combat_agent_factory as mock_combat_agent_factory

from thyra_bramble_wall import GIFT

pytestmark = [pytest.mark.pack_acceptance, pytest.mark.usefixtures("reset_db_pool")]


@pytest.mark.parametrize(
    "opening_total,lookout_total,bark,fate,cancelled",
    [
        pytest.param(19, 19, True, True, False, id="bark-and-faith-held"),
    ],
)
async def test_faith_changes_the_hit_and_expires(
    opening_total: int | None, lookout_total: int, bark: bool, fate: bool, cancelled: bool, rolls
) -> None:
    await faith_changes_the_hit_and_expires(opening_total, lookout_total, bark, fate, cancelled, rolls)


@pytest.mark.parametrize("fate", [True], ids=["held-followup"])
async def test_departure_preserves_the_original_attack(fate: bool, rolls) -> None:
    await departure_preserves_the_original_attack(fate, rolls)


async def test_faith_refuses_a_wall(rolls) -> None:
    await faith_refuses_excluded_targets("wall", rolls, wall_kind=GIFT)
