import json
from types import EllipsisType
from unittest.mock import AsyncMock, MagicMock

import pytest
from livekit.agents.llm import ToolError
from sample_fixtures import make_context, make_db_mod

from crafting_tools import _query_available_workspaces_impl, _rent_workspace_impl
from role_archetypes import DISPOSITION_INDEX, DISPOSITIONS


def _pricing():
    """A pricing_mod seam returning the economy SSOT values (story-011), so
    rent_workspace prices without a live DB. Mirrors pricing.json."""
    mod = MagicMock()
    mod.get_economy_pricing = AsyncMock(
        return_value={
            "repair_cost_sp": {"common": 2, "uncommon": 10, "rare": 50, "legendary": 200},
            "disposition_multipliers": {"friendly": 0.8, "trusted": 0.6},
            "silver_per_gold": 10,
        }
    )
    return mod


def _content(settlement_tier: str = "city", *, location: dict | EllipsisType | None = ...):
    """Stub the workspace location and NPC content reads."""
    mod = MagicMock()
    if location is ...:
        location = {
            "id": "accord_guild_hall",
            "settlement_tier": settlement_tier,
            "tags": ["forge", "laboratory"],
        }
    mod.get_location = AsyncMock(return_value=location)
    mod.get_npc = AsyncMock(return_value=None)
    return mod


def _queries(*, accessible=None, disposition="neutral", player=None, present_npc_ids=("grimjaw",)):
    mod = MagicMock()
    mod.read_workspace_access = AsyncMock(return_value=accessible or ["field"])
    mod.get_npc_disposition = AsyncMock(return_value=disposition)
    mod.get_player = AsyncMock(return_value=player or {"player_id": "player_1", "gold": 15})
    mod.get_npcs_at_location = AsyncMock(return_value=[{"id": nid} for nid in present_npc_ids])
    return mod


class TestQueryAvailableWorkspaces:
    async def test_invalid_target_fails_before_reads(self):
        queries = _queries()
        pricing = _pricing()
        with pytest.raises(ToolError, match="Invalid npc_id"):
            await _query_available_workspaces_impl(
                make_context(),
                "bad npc",
                queries_mod=queries,
                crafting_queries_mod=queries,
                relationship_queries_mod=queries,
                pricing_mod=pricing,
                content_mod=_content(),
            )
        queries.read_workspace_access.assert_not_awaited()
        pricing.get_economy_pricing.assert_not_awaited()

    async def test_without_target_returns_disposition_prices_and_no_bare_base(self):
        ctx = make_context()
        queries = _queries(accessible=["field", "forge"])
        result = json.loads(
            await _query_available_workspaces_impl(
                ctx,
                queries_mod=queries,
                crafting_queries_mod=queries,
                relationship_queries_mod=queries,
                pricing_mod=_pricing(),
                content_mod=_content(),
            )
        )
        assert set(result["accessible"]) == {"field", "forge"}
        prices = {entry["workspace_type"]: entry["prices_sp_per_day_by_disposition"] for entry in result["rentable"]}
        assert prices["workshop"] == {"neutral": 2, "friendly": 2, "trusted": 0}
        assert prices["forge"] == {"neutral": 5, "friendly": 4, "trusted": 0}
        assert prices["laboratory"] == {"neutral": 10, "friendly": 8, "trusted": 0}
        assert prices["forge_laboratory"] == {"neutral": 12, "friendly": 10, "trusted": 0}
        assert "base_price_sp" not in json.dumps(result)

    async def test_untargeted_table_covers_every_rentable_ladder_tier(self):
        # The tier list must come from the canonical ladder (role_archetypes.DISPOSITIONS),
        # not a hand-copied tuple: a tier added above neutral that the table omits puts the
        # DM back to quoting a price that player never pays.
        expected = {tier for tier in DISPOSITIONS if DISPOSITION_INDEX[tier] >= DISPOSITION_INDEX["neutral"]}
        queries = _queries()
        result = json.loads(
            await _query_available_workspaces_impl(
                make_context(),
                queries_mod=queries,
                crafting_queries_mod=queries,
                relationship_queries_mod=queries,
                pricing_mod=_pricing(),
                content_mod=_content(),
            )
        )
        assert result["rentable"]
        for entry in result["rentable"]:
            assert set(entry["prices_sp_per_day_by_disposition"]) == expected

    async def test_target_returns_trusted_players_free_daily_quote(self):
        queries = _queries(disposition="trusted")
        result = json.loads(
            await _query_available_workspaces_impl(
                make_context(),
                "grimjaw",
                queries_mod=queries,
                crafting_queries_mod=queries,
                relationship_queries_mod=queries,
                pricing_mod=_pricing(),
                content_mod=_content(),
            )
        )
        assert result["quoted_for_npc_id"] == "grimjaw"
        assert result["disposition"] == "trusted"
        assert result["rentable"] == [
            {"workspace_type": workspace_type, "available": True, "price_sp_per_day": 0.0}
            for workspace_type in ("workshop", "forge", "laboratory", "forge_laboratory")
        ]

    async def test_absent_target_refuses_before_reading_disposition(self):
        queries = _queries(present_npc_ids=())
        pricing = _pricing()
        with pytest.raises(ToolError, match="isn't here"):
            await _query_available_workspaces_impl(
                make_context(),
                "grimjaw",
                queries_mod=queries,
                crafting_queries_mod=queries,
                relationship_queries_mod=queries,
                pricing_mod=pricing,
                content_mod=_content(),
            )
        queries.get_npc_disposition.assert_not_awaited()
        pricing.get_economy_pricing.assert_not_awaited()

    async def test_below_neutral_target_preserves_accessible_and_marks_rentals_unavailable(self):
        queries = _queries(accessible=["field", "forge"], disposition="hostile")
        result = json.loads(
            await _query_available_workspaces_impl(
                make_context(),
                "grimjaw",
                queries_mod=queries,
                crafting_queries_mod=queries,
                relationship_queries_mod=queries,
                pricing_mod=_pricing(),
                content_mod=_content(),
            )
        )
        assert set(result["accessible"]) == {"field", "forge"}
        assert all(entry["available"] is False and entry["reason"] for entry in result["rentable"])
        assert all("price_sp_per_day" not in entry for entry in result["rentable"])

    async def test_off_tier_target_raises_toolerror(self):
        with pytest.raises(ToolError, match="invalid disposition"):
            queries = _queries(disposition="grumpy")
            await _query_available_workspaces_impl(
                make_context(),
                "grimjaw",
                queries_mod=queries,
                crafting_queries_mod=queries,
                relationship_queries_mod=queries,
                pricing_mod=_pricing(),
                content_mod=_content(),
            )

    @pytest.mark.parametrize(
        "disposition,expected_daily",
        [("neutral", 5.0), ("friendly", 4.0), ("trusted", 0.0)],
    )
    async def test_npc_daily_quote_times_days_equals_charge_and_debit(self, disposition, expected_daily):
        days = 3
        starting_gold = 15.0
        queries = _queries(disposition=disposition, player={"player_id": "player_1", "gold": starting_gold})
        pricing = _pricing()
        quote_result = json.loads(
            await _query_available_workspaces_impl(
                make_context(),
                "grimjaw",
                queries_mod=queries,
                crafting_queries_mod=queries,
                relationship_queries_mod=queries,
                pricing_mod=pricing,
                content_mod=_content(),
            )
        )
        daily_quote = next(entry for entry in quote_result["rentable"] if entry["workspace_type"] == "forge")[
            "price_sp_per_day"
        ]

        db_mod, _ = make_db_mod()
        mutations = MagicMock()
        inventory = MagicMock(debit_player_gold=AsyncMock(return_value={"new_balance": 14.8}))
        mutations.create_workspace_rental = AsyncMock(return_value="rent_quote_parity")
        rental = json.loads(
            await _rent_workspace_impl(
                make_context(),
                "forge",
                "grimjaw",
                days,
                db_mod=db_mod,
                queries_mod=queries,
                relationship_queries_mod=queries,
                mutations_mod=mutations,
                inv_mutations_mod=inventory,
                content_mod=_content(),
                pricing_mod=pricing,
            )
        )

        assert daily_quote == pytest.approx(expected_daily)
        assert rental["price_sp"] == pytest.approx(daily_quote * days)
        if daily_quote == 0.0:
            inventory.debit_player_gold.assert_not_awaited()
        else:
            assert inventory.debit_player_gold.await_args.args[1] == pytest.approx(daily_quote * days / 10)


class TestRentWorkspace:
    async def test_neutral_rents_at_full_price_and_debits_gold(self):
        db_mod, _ = make_db_mod()
        queries = _queries(disposition="neutral", player={"player_id": "player_1", "gold": 15})
        mutations = MagicMock()
        inventory = MagicMock(debit_player_gold=AsyncMock(return_value={"new_balance": 14.8}))
        mutations.create_workspace_rental = AsyncMock(return_value="rent_abc")
        result = json.loads(
            await _rent_workspace_impl(
                make_context(),
                "forge",
                "grimjaw",
                1,
                db_mod=db_mod,
                queries_mod=queries,
                relationship_queries_mod=queries,
                mutations_mod=mutations,
                inv_mutations_mod=inventory,
                content_mod=_content(),
                pricing_mod=_pricing(),
            )
        )
        assert result["price_sp"] == pytest.approx(5.0)
        inventory.debit_player_gold.assert_awaited_once()
        assert inventory.debit_player_gold.call_args.args[1] == 0.5
        mutations.create_workspace_rental.assert_awaited_once()

    async def test_friendly_discount_rounds_away_for_workshop(self):
        db_mod, _ = make_db_mod()
        mutations = MagicMock()
        inventory = MagicMock(debit_player_gold=AsyncMock(return_value={"new_balance": 14.8}))
        mutations.create_workspace_rental = AsyncMock(return_value="rent_x")
        queries = _queries(disposition="friendly")
        result = json.loads(
            await _rent_workspace_impl(
                make_context(),
                "workshop",
                "grimjaw",
                1,
                db_mod=db_mod,
                queries_mod=queries,
                relationship_queries_mod=queries,
                mutations_mod=mutations,
                inv_mutations_mod=inventory,
                content_mod=_content(),
                pricing_mod=_pricing(),
            )
        )
        assert result["price_sp"] == 2
        assert inventory.debit_player_gold.await_args.args[1] == 0.2

    async def test_below_neutral_refuses(self):
        db_mod, _ = make_db_mod()
        with pytest.raises(ToolError):
            queries = _queries(disposition="hostile")
            await _rent_workspace_impl(
                make_context(),
                "forge",
                "grimjaw",
                1,
                db_mod=db_mod,
                queries_mod=queries,
                relationship_queries_mod=queries,
                mutations_mod=MagicMock(),
                content_mod=_content(),
                pricing_mod=_pricing(),
            )

    async def test_absent_npc_refuses_before_debit(self):
        db_mod, _ = make_db_mod()
        mutations = MagicMock()
        inventory = MagicMock(debit_player_gold=AsyncMock(return_value={"new_balance": 14.8}))
        mutations.create_workspace_rental = AsyncMock()
        with pytest.raises(ToolError, match="grimjaw isn't here to rent a workspace from"):
            queries = _queries(present_npc_ids=())
            await _rent_workspace_impl(
                make_context(),
                "forge",
                "grimjaw",
                1,
                db_mod=db_mod,
                queries_mod=queries,
                relationship_queries_mod=queries,
                mutations_mod=mutations,
                inv_mutations_mod=inventory,
                content_mod=_content(),
            )
        inventory.debit_player_gold.assert_not_awaited()
        mutations.create_workspace_rental.assert_not_awaited()

    async def test_rejects_field_workspace(self):
        db_mod, _ = make_db_mod()
        with pytest.raises(ToolError):
            queries = _queries()
            await _rent_workspace_impl(
                make_context(),
                "field",
                "grimjaw",
                1,
                db_mod=db_mod,
                queries_mod=queries,
                relationship_queries_mod=queries,
                mutations_mod=MagicMock(),
            )

    async def test_off_tier_disposition_raises_toolerror(self):
        # A content NPC whose default_disposition is not a canonical tier makes
        # compute_rental_price raise ValueError; rent_workspace must surface it as
        # ToolError (ADR 0002), not leak the raw exception.
        db_mod, _ = make_db_mod()
        with pytest.raises(ToolError, match="invalid disposition"):
            queries = _queries(disposition="grumpy")
            await _rent_workspace_impl(
                make_context(),
                "forge",
                "grimjaw",
                1,
                db_mod=db_mod,
                queries_mod=queries,
                relationship_queries_mod=queries,
                mutations_mod=MagicMock(),
                content_mod=_content(),
                pricing_mod=_pricing(),
            )

    async def test_rejects_zero_days(self):
        db_mod, _ = make_db_mod()
        with pytest.raises(ToolError):
            queries = _queries()
            await _rent_workspace_impl(
                make_context(),
                "forge",
                "grimjaw",
                0,
                db_mod=db_mod,
                queries_mod=queries,
                relationship_queries_mod=queries,
                mutations_mod=MagicMock(),
            )
