"""Authored deeds through registered tools and caller-owned transactions."""

from unittest.mock import patch

import pytest
from acceptance._capstone_helpers import _d20
from patron_deed_producer_fixtures import GIFT, advancement, check_rollback, checks, journals, offer, rows
from patron_deed_producer_fixtures import mock_combat_agent_factory as mock_combat_agent_factory
from patron_deed_producer_fixtures import walk as walk

# Veythar's Lorekeeper's Insight deed and rollback.
pytestmark = pytest.mark.pack_acceptance


@pytest.mark.parametrize("face", [20, 1])
async def test_gift_deed(walk, face):
    await checks(walk)
    await offer(walk)
    before = await advancement(walk)
    with patch("check_resolution.dice_roll", return_value=_d20(face)):
        result = await walk.command("activate", {"id": GIFT})
    assert result["outcome"] == ("success" if face == 20 else "failure")
    await journals(walk, [{"discovered_lore": "pending"} if face == 20 else {}, {}])
    assert (await rows(walk))[0]["patron_gifts"][GIFT] == {"spent": True, "pending": None}
    assert await advancement(walk) == before


@pytest.mark.parametrize("producer", ["gift"])
async def test_check_rollback(walk, producer):
    await check_rollback(walk, producer)
