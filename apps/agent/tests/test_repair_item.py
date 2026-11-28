"""Apply the disposition multiplier once so the debit agrees with the REST quote."""

import json
from unittest.mock import AsyncMock, MagicMock

import pytest
from livekit.agents.llm import ToolError
from sample_fixtures import make_context, make_db_mod

import repair_item


def _item(
    *,
    item_id="longsword_guild",
    rarity="common",
    tier: str | None = "standard",
    current_hits: int | None = 3,
    name="Longsword",
):
    slot = {"quantity": 1, "equipped": True}
    if current_hits is not None:
        slot["current_hits"] = current_hits
    item = {"id": item_id, "name": name, "rarity": rarity, "slot_info": slot}
    if tier is not None:
        item["durability_tier"] = tier
    return item


def _repair_kwargs(*, item, disposition="neutral", crafting_tier="master", gold=15.0, npc_present=True):
    db_mod, _conn = make_db_mod()
    queries = MagicMock()
    player = {"player_id": "player_1", "gold": gold}
    if crafting_tier != "untrained":
        player["skill_tiers"] = {"crafting": crafting_tier}
    queries.get_player = AsyncMock(return_value=player)
    queries.consumable_stacks = AsyncMock(return_value=[(None, item["slot_info"])] if item else [])
    queries.get_npcs_at_location = AsyncMock(return_value=[{"id": "grimjaw"}] if npc_present else [])
    queries.get_npc_disposition = AsyncMock(return_value=disposition)
    inv_mutations = MagicMock()
    inv_mutations.update_item_durability = AsyncMock()
    inv_mutations.debit_player_gold = AsyncMock(return_value={"new_balance": 14.8})
    content = MagicMock()
    content.get_npc = AsyncMock(return_value=None)
    material = item if item and item.get("type") == "material" else None
    content.get_item = AsyncMock(return_value=None if material else item)
    content.get_material_definition = AsyncMock(return_value=material)
    # Pricing comes from the DB-loaded SSOT (story-011); inject the economy values
    # so the tool's charge math matches the REST quote without a live DB.
    pricing = MagicMock()
    pricing.get_economy_pricing = AsyncMock(
        return_value={
            "repair_cost_sp": {"common": 2, "uncommon": 10, "rare": 50, "legendary": 200},
            "disposition_multipliers": {"friendly": 0.8, "trusted": 0.6},
            "silver_per_gold": 10,
        }
    )
    return (
        {
            "db_mod": db_mod,
            "queries_mod": queries,
            "inv_mutations_mod": inv_mutations,
            "content_mod": content,
            "pricing_mod": pricing,
        },
        inv_mutations,
    )


async def test_below_skill_tier_raises_no_writes():
    kwargs, inv_mutations = _repair_kwargs(item=_item(tier="reinforced", current_hits=5), crafting_tier="untrained")
    with pytest.raises(ToolError, match="Crafting"):
        await repair_item._repair_item_impl(make_context(), "longsword_guild", "grimjaw", **kwargs)
    inv_mutations.update_item_durability.assert_not_awaited()
    inv_mutations.debit_player_gold.assert_not_awaited()


async def test_absent_npc_refuses_no_writes():
    kwargs, inv_mutations = _repair_kwargs(item=_item(current_hits=3), npc_present=False)
    with pytest.raises(ToolError, match="isn't here"):
        await repair_item._repair_item_impl(make_context(), "longsword_guild", "grimjaw", **kwargs)
    inv_mutations.update_item_durability.assert_not_awaited()
    inv_mutations.debit_player_gold.assert_not_awaited()


async def test_below_neutral_disposition_refuses_no_writes():
    kwargs, inv_mutations = _repair_kwargs(item=_item(current_hits=3), disposition="unfriendly")
    with pytest.raises(ToolError):
        await repair_item._repair_item_impl(make_context(), "longsword_guild", "grimjaw", **kwargs)
    inv_mutations.update_item_durability.assert_not_awaited()
    inv_mutations.debit_player_gold.assert_not_awaited()


async def test_item_not_damaged_refuses():
    kwargs, inv_mutations = _repair_kwargs(item=_item(tier="standard", current_hits=10))
    with pytest.raises(ToolError, match="not damaged"):
        await repair_item._repair_item_impl(make_context(), "longsword_guild", "grimjaw", **kwargs)
    inv_mutations.update_item_durability.assert_not_awaited()


async def test_missing_current_hits_reads_as_full_and_refuses():
    kwargs, inv_mutations = _repair_kwargs(item=_item(tier="standard", current_hits=None))
    with pytest.raises(ToolError, match="not damaged"):
        await repair_item._repair_item_impl(make_context(), "longsword_guild", "grimjaw", **kwargs)
    inv_mutations.update_item_durability.assert_not_awaited()


@pytest.mark.parametrize(
    ("stacks", "repaired"),
    [
        (
            [
                (None, {"quantity": 1, "current_hits": 10}),
                ("thornwatch", {"quantity": 1, "equipped": True, "current_hits": 3}),
            ],
            "thornwatch",
        ),
        (
            [
                (None, {"quantity": 1, "current_hits": 3}),
                ("thornwatch", {"quantity": 1, "equipped": True, "current_hits": 2}),
            ],
            "thornwatch",
        ),
        ([(None, {"quantity": 1}), ("thornwatch", {"quantity": 1, "current_hits": 3})], "thornwatch"),
    ],
)
async def test_repairs_the_worn_damaged_stack_of_one_item(stacks, repaired):
    kwargs, inv_mutations = _repair_kwargs(item=_item())
    kwargs["queries_mod"].consumable_stacks = AsyncMock(return_value=stacks)
    receipt = json.loads(await repair_item._repair_item_impl(make_context(), "longsword_guild", "grimjaw", **kwargs))
    assert receipt["stolen_from"] == repaired
    assert inv_mutations.update_item_durability.await_args.kwargs["stolen_from"] == repaired


async def test_item_not_found_raises():
    kwargs, _ = _repair_kwargs(item=None)
    with pytest.raises(ToolError, match="aren't carrying"):
        await repair_item._repair_item_impl(make_context(), "missing_item", "grimjaw", **kwargs)


async def test_non_durable_item_not_repairable():
    kwargs, inv_mutations = _repair_kwargs(item=_item(tier=None, current_hits=None))
    with pytest.raises(ToolError, match="cannot be repaired"):
        await repair_item._repair_item_impl(make_context(), "longsword_guild", "grimjaw", **kwargs)
    inv_mutations.update_item_durability.assert_not_awaited()


async def test_material_refused_by_name_without_writes():
    item = {"id": "wolf_pelt", "name": "Wolf Pelt", "type": "material", "slot_info": {"quantity": 3}}
    kwargs, inv_mutations = _repair_kwargs(item=item)
    with pytest.raises(ToolError, match=r"Wolf Pelt.*material"):
        await repair_item._repair_item_impl(make_context(), "wolf_pelt", "grimjaw", **kwargs)
    inv_mutations.debit_player_gold.assert_not_awaited()
    inv_mutations.update_item_durability.assert_not_awaited()


async def test_malformed_durability_tier_raises_toolerror_not_valueerror():
    kwargs, inv_mutations = _repair_kwargs(item=_item(tier="indestructible", current_hits=2))
    with pytest.raises(ToolError, match="unrepairable durability tier"):
        await repair_item._repair_item_impl(make_context(), "longsword_guild", "grimjaw", **kwargs)
    inv_mutations.update_item_durability.assert_not_awaited()


async def test_trusted_common_repair_rounds_to_one_silver():
    kwargs, inv_mutations = _repair_kwargs(
        item=_item(rarity="common", tier="standard", current_hits=3), disposition="trusted", gold=15.0
    )
    raw = await repair_item._repair_item_impl(make_context(), "longsword_guild", "grimjaw", **kwargs)
    result = json.loads(raw)
    assert result == {"item_id": "longsword_guild", "stolen_from": None, "restored_to": 10, "price_sp": 1}
    inv_mutations.update_item_durability.assert_awaited_once()
    assert inv_mutations.update_item_durability.await_args.args[:3] == ("player_1", "longsword_guild", 10)
    inv_mutations.debit_player_gold.assert_awaited_once()
    assert inv_mutations.debit_player_gold.await_args.args[0] == "player_1"
    assert inv_mutations.debit_player_gold.await_args.args[1] == 0.1


async def test_friendly_discount_rounds_away_for_common_repair():
    kwargs, inv_mutations = _repair_kwargs(
        item=_item(rarity="common", tier="standard", current_hits=3), disposition="friendly", gold=15.0
    )
    result = json.loads(await repair_item._repair_item_impl(make_context(), "longsword_guild", "grimjaw", **kwargs))
    assert result["price_sp"] == 2
    assert inv_mutations.debit_player_gold.await_args.args[1] == 0.2


def test_repair_item_registered_on_blacksmith_not_dispatch():
    from blacksmith_agent import BLACKSMITH_TOOLS
    from dispatch_agent import DISPATCH_TOOLS
    from llm_config import MAX_STRICT_TOOLS

    assert repair_item.repair_item in BLACKSMITH_TOOLS
    assert repair_item.repair_item not in DISPATCH_TOOLS
    assert len(BLACKSMITH_TOOLS) <= MAX_STRICT_TOOLS


@pytest.mark.parametrize(
    "player_tier,required_tier,expected",
    [
        ("untrained", "trained", False),
        ("trained", "trained", True),
        ("master", "expert", True),
        ("expert", "master", False),
        ("untrained", "untrained", True),
    ],
)
def test_can_repair_tier(player_tier, required_tier, expected):
    assert repair_item._can_repair_tier(player_tier, required_tier) is expected
