# proof-family: combat
"""Authored rules exercised by the spell last enemy harness."""

import pytest
from acceptance.test_spell_last_enemy import cleave_counts_after_each_swing, spell_and_weapon_share_dramatic_label

pytestmark = pytest.mark.pack_acceptance


@pytest.mark.parametrize(
    ("face", "lethal", "opening", "held", "roster", "expected"),
    [
        (15, False, False, True, "single", "last_enemy"),
        (15, False, True, True, "single", "first_attack"),
    ],
    ids=["reloaded", "reloaded-opener"],
)
async def test_spell_and_weapon_share_dramatic_label(
    reset_db_pool: str, face: int, lethal: bool, opening: bool, held: bool, roster: str, expected: str, rolls
) -> None:
    await spell_and_weapon_share_dramatic_label(face, lethal, opening, held, roster, expected, rolls)


@pytest.mark.parametrize(
    "held",
    [
        True,
    ],
    ids=["reloaded"],
)
async def test_cleave_counts_after_each_swing(reset_db_pool: str, held: bool, rolls) -> None:
    await cleave_counts_after_each_swing(held, rolls)
