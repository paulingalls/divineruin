"""Follower abilities through the registered DM verbs."""

import pytest
from patron_ability_walk import AbilityWalk

from _gods_content import load_gods

# Weight of Truth and named passive and automatic gift rows.
pytestmark = pytest.mark.pack_acceptance

TRUTH = "valdris_weight_of_truth"


@pytest.mark.parametrize("rest_type", ["short", "long"])
async def test_weight_of_truth_spends_and_recharges(dev_db_pool, rest_type):
    async with AbilityWalk(dev_db_pool) as w:
        await w.patch(divine_favor={"patron": "valdris", "level": 0, "max": 100})
        result = await w.use(TRUTH)
        gift = next(g["layer_1_gift"] for g in load_gods() if g["god_id"] == "valdris")
        assert result["effect"] == gift["effect"] and result["dm_cue"]
        assert "short rest" in await w.use(TRUTH, error=True)
        await w.command("rest", {"rest_type": rest_type, "use_song_of_rest": False})
        assert (await w.row())["patron_gifts"][TRUTH] == {"spent": False}
        await w.use(TRUTH)


@pytest.mark.parametrize(
    "patron,ability_id",
    [
        ("veythar", "veythar_scholars_ward"),
        ("kaelen", "kaelen_warriors_endurance"),
        ("nythera", "nythera_tidewalker"),
    ],
)
async def test_engine_passives_are_eligible_but_never_spend(dev_db_pool, patron, ability_id):
    async with AbilityWalk(dev_db_pool) as w:
        await w.patch(divine_favor={"patron": patron, "level": 0, "max": 100})
        before = await w.state()
        ability = next(a for a in await w.abilities() if a["id"] == ability_id)
        assert ability["status"] == "active" and ability["eligible"] and not ability["available"]
        assert "always-on" in ability["reason"]
        assert "always-on" in await w.use(ability_id, error=True)
        assert await w.state() == before


@pytest.mark.parametrize(
    "patron, level, gift_id, name, tier, recharge",
    [
        ("mortaen", 0, "mortaen_death_ward", "Death Ward", "Acknowledged", "long_rest"),
        ("orenthel", 75, "orenthel_dawns_embrace", "Dawn's Embrace", "Exalted", "per_session"),
    ],
)
async def test_automatic_gift_discovery_and_direct_activation_refusal(
    dev_db_pool, patron, level, gift_id, name, tier, recharge
):
    async with AbilityWalk(dev_db_pool) as w:
        await w.patch(divine_favor={"patron": patron, "level": level, "max": 100})
        ability = next(a for a in await w.abilities() if a["id"] == gift_id)
        assert (ability["name"], ability["tier"], ability["status"], ability["recharge"]) == (
            name,
            tier,
            "active",
            recharge,
        )
        assert ability["available"] and not ability["spent"]
        assert "automatically when damage" in ability["activation_hint"]
        before = await w.row()
        assert "cannot be activated directly" in (await w.use(gift_id, error=True)).lower()
        assert await w.row() == before
