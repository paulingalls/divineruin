"""Unbound discovery, activation and Echo behavior through production routes."""

import pytest
from _unbound_path_fixtures import MilestoneWalk

# Actual Unbound refusals across the complete shipped patron catalog.
pytestmark = pytest.mark.pack_acceptance


async def test_unbound_refuses_all_patron_abilities(dev_db_pool):
    from _gods_content import load_gods

    catalog = load_gods()
    assert catalog
    tiers, gifts = set(), set()
    for god in catalog:
        assert set(god["layer_3_tier_abilities"]) == {"acknowledged", "devoted", "exalted"}
        tiers.update(a["id"] for a in god["layer_3_tier_abilities"].values())
        gifts.add(god["layer_1_gift"]["id"])
    assert tiers.isdisjoint(gifts)
    assert all(tiers | gifts)
    async with MilestoneWalk(dev_db_pool) as w:
        await w.patch(divine_favor={"patron": "none", "level": 0, "max": 100})
        await w.encounter()
        assert await w.abilities() == []
        before = await w.row()
        for token in sorted(tiers | gifts):
            try:
                refusal = await w.use(token, error=True)
            except AssertionError as error:
                raise AssertionError(f"{token}: {error}") from error
            expected = (
                "offer_id"
                if token in ("kismet_fates_thread", "kismet_lucky")
                else "Unbound"
                if token in tiers or token == "valdris_weight_of_truth"
                else "requires an active Veythar gift"
                if token == "veythar_lorekeepers_insight"
                else "requires an active Syrath gift"
                if token == "syrath_shadow_veil"
                else "not an activatable capability"
            )
            assert expected in refusal, (token, refusal)
        assert await w.row() == before
        assert await w.abilities() == []
