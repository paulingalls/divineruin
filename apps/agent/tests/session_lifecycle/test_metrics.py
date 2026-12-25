import json
import time
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from inventory_snapshot_fixture import inventory_item, snapshot_query
from quest_fixtures import quest_progress
from sample_fixtures import fake_location_content, make_context, mock_txn
from session_lifecycle._helpers import _make_context

from npc_presence import NPCPresence
from session_data import SessionData

SAMPLE_PLAYER = {
    "player_id": "player_1",
    "name": "Kael",
    "class": "warrior",
    "level": 1,
    "xp": 0,
    "attributes": {
        "strength": 14,
        "dexterity": 12,
        "constitution": 13,
        "intelligence": 10,
        "wisdom": 11,
        "charisma": 8,
    },
    "proficiencies": ["athletics", "stealth", "perception"],
    "saving_throw_proficiencies": ["strength", "constitution"],
    "equipment": {
        "main_hand": {
            "id": "longsword_guild",
            "name": "Longsword",
            "damage": "1d8",
            "damage_type": "slashing",
            "properties": [],
        }
    },
    "hp": {"current": 25, "max": 25},
    "ac": 14,
}

SAMPLE_ITEM = {
    "id": "health_potion",
    "name": "Health Potion",
    "type": "consumable",
    "description": "A glowing red vial.",
    "rarity": "common",
}

SAMPLE_LOCATION = {
    "region_type": "city",
    "id": "accord_guild_hall",
    "name": "Guild Hall",
    "description": "Heavy oak doors open onto a hall.",
    "atmosphere": "busy, purposeful",
    "key_features": ["the main counter"],
    "hidden_elements": [],
    "exits": {
        "south": {"destination": "accord_market_square"},
    },
    "tags": ["guild"],
    "conditions": {},
}

SAMPLE_DESTINATION = {
    "corruption_level": 0,
    "region_type": "city",
    "id": "accord_market_square",
    "name": "Market Square",
    "description": "A bustling open-air market.",
    "atmosphere": "noisy, chaotic",
    "ambient_sounds": "market_bustle",
    "key_features": ["merchant stalls"],
    "hidden_elements": [],
    "exits": {"north": {"destination": "accord_guild_hall"}},
    "tags": ["market"],
    "conditions": {},
}

SAMPLE_QUEST = {
    "id": "greyvale_anomaly",
    "name": "The Greyvale Anomaly",
    "stages": [
        {"id": "investigate", "objective": "Investigate the strange lights near Greyvale.", "on_complete": {"xp": 50}},
        {"id": "find", "objective": "Find the source of the anomaly.", "on_complete": {"xp": 100}},
    ],
}


class TestSessionMetricsFields:
    def test_default_metrics(self):
        sd = SessionData(player_id="p1", location_id="loc1")
        assert sd.session_xp_earned == 0
        assert sd.session_items_found == []
        assert sd.session_quests_progressed == []
        assert sd.session_locations_visited == []
        assert sd.player_disconnected is False
        assert sd.disconnect_time == 0.0


class TestMetricsAccumulation:
    @pytest.mark.asyncio
    async def test_quest_xp_tracks_metric(self):
        """Session XP measures the primary player's distributed share rather than the stage total."""
        from quest_tools import _update_quest_impl

        quest = {
            "id": "test_errand",
            "name": "A Test Errand",
            "stages": [
                {"id": "first", "objective": "Do the thing", "on_complete": {"xp": 50}},
                {"id": "second", "objective": "Do the other thing", "on_complete": {"xp": 30}},
            ],
        }

        mock_db = MagicMock()
        mock_conn = MagicMock()
        mock_db.transaction = lambda: mock_txn(mock_conn)
        mock_mutations = MagicMock()
        mock_mutations.set_player_quest = AsyncMock()
        mock_mutations.update_player_xp = AsyncMock()
        mock_queries = MagicMock()
        mock_queries.get_player = AsyncMock(return_value=SAMPLE_PLAYER)
        mock_queries.get_player_quest = AsyncMock(return_value=quest_progress(quest["stages"], 0))
        mock_content = MagicMock()
        mock_content.get_quest = AsyncMock(return_value=quest)
        mock_content.get_item = AsyncMock(return_value=None)

        ctx = _make_context()
        await _update_quest_impl(
            ctx,
            "test_errand",
            1,
            db_mod=mock_db,
            mutations=mock_mutations,
            queries=mock_queries,
            quest_queries=mock_queries,
            relationship_queries=mock_queries,
            content=mock_content,
        )
        assert ctx.userdata.session_xp_earned == 50

        mock_queries.get_player_quest = AsyncMock(return_value=quest_progress(quest["stages"], 1))
        await _update_quest_impl(
            ctx,
            "test_errand",
            2,
            db_mod=mock_db,
            mutations=mock_mutations,
            queries=mock_queries,
            quest_queries=mock_queries,
            relationship_queries=mock_queries,
            content=mock_content,
        )
        assert ctx.userdata.session_xp_earned == 80

    @pytest.mark.asyncio
    async def test_transact_gain_tracks_metric(self):
        from inventory_tools import _transact_impl

        mock_db = MagicMock()
        mock_conn = MagicMock()
        mock_db.transaction = lambda: mock_txn(mock_conn)
        mock_mutations = MagicMock()
        mock_mutations.add_inventory_item = AsyncMock()
        mock_queries = MagicMock()
        mock_queries.get_player_inventory = AsyncMock(return_value=[SAMPLE_ITEM])
        mock_queries.get_inventory_snapshot = snapshot_query([inventory_item(**SAMPLE_ITEM)])
        mock_content = MagicMock()
        mock_content.get_item = AsyncMock(return_value=SAMPLE_ITEM)

        ctx = _make_context()
        await _transact_impl(
            ctx,
            item_id="health_potion",
            delta=2,
            source="looted",
            db_mod=mock_db,
            mutations=mock_mutations,
            queries=mock_queries,
            content=mock_content,
        )
        assert ctx.userdata.session_items_found == ["Health Potion"]

    @pytest.mark.asyncio
    async def test_guest_transact_find_stays_off_the_host_recap(self):
        """A guest's finds must not appear in the host's recap."""
        from inventory_tools import _transact_impl

        mock_db = MagicMock()
        mock_db.transaction = lambda: mock_txn(MagicMock())
        mock_mutations = MagicMock(add_inventory_item=AsyncMock())
        mock_queries = MagicMock(
            get_player_inventory=AsyncMock(return_value=[SAMPLE_ITEM]),
            get_inventory_snapshot=snapshot_query([inventory_item(**SAMPLE_ITEM)]),
        )
        mock_content = MagicMock(get_item=AsyncMock(return_value=SAMPLE_ITEM))
        ctx = make_context(party_member_ids=["player_2"])
        deps = dict(db_mod=mock_db, mutations=mock_mutations, queries=mock_queries, content=mock_content)

        for actor in ("player_1", "player_1", "player_2"):
            with ctx.userdata._bind_authenticated_actor(actor, 1, lambda *_: None):
                await _transact_impl(ctx, item_id="health_potion", delta=1, source="looted", **deps)

        assert mock_mutations.add_inventory_item.await_count == 3
        assert ctx.userdata.session_items_found == ["Health Potion"]
        metrics = ctx.userdata.player_summary_metrics
        assert metrics["player_1"]["items_found"] == ["Health Potion"]
        assert metrics["player_2"]["items_found"] == ["Health Potion"]
        mock_mutations.add_inventory_item.reset_mock()
        ctx.userdata.session_items_found.clear()
        with ctx.userdata._bind_authenticated_actor("player_2", 1, lambda *_: None):
            await _transact_impl(ctx, item_id="health_potion", delta=1, source="looted", **deps)
        assert mock_mutations.add_inventory_item.await_count == 1
        assert ctx.userdata.session_items_found == []

    @pytest.mark.asyncio
    async def test_update_quest_tracks_metric(self):
        from quest_tools import _update_quest_impl

        mock_db = MagicMock()
        mock_conn = MagicMock()
        mock_db.transaction = lambda: mock_txn(mock_conn)
        mock_mutations = MagicMock()
        mock_mutations.set_player_quest = AsyncMock()
        mock_queries = MagicMock()
        mock_queries.get_player_quest = AsyncMock(return_value=None)
        mock_content = MagicMock()
        mock_content.get_quest = AsyncMock(return_value=SAMPLE_QUEST)

        ctx = _make_context()
        await _update_quest_impl(
            ctx,
            quest_id="greyvale_anomaly",
            new_stage_id=0,
            db_mod=mock_db,
            mutations=mock_mutations,
            queries=mock_queries,
            quest_queries=mock_queries,
            relationship_queries=mock_queries,
            content=mock_content,
        )
        assert ctx.userdata.session_quests_progressed == ["greyvale_anomaly"]

    @pytest.mark.asyncio
    async def test_move_player_tracks_metric(self):
        from movement_tools import _move_player_impl

        mock_db = MagicMock()
        mock_conn = AsyncMock()
        mock_db.transaction = lambda: mock_txn(mock_conn)
        mock_db.extract_exit_connections = MagicMock(return_value=[])
        mock_mutations = MagicMock()
        mock_mutations.update_player_location = AsyncMock()
        mock_mutations.upsert_map_progress = AsyncMock()
        mock_mutations.record_departure = AsyncMock()
        mock_queries = MagicMock()
        mock_queries.get_player = AsyncMock(return_value=SAMPLE_PLAYER)
        mock_queries.get_players_for_update = AsyncMock(
            side_effect=lambda ids, **_: {pid: SAMPLE_PLAYER for pid in ids}
        )
        mock_queries.get_active_player_quests = AsyncMock(return_value=[])
        mock_queries.get_npc_presence = AsyncMock(return_value=NPCPresence([], [], {}))
        mock_queries.get_npc_dispositions = AsyncMock(return_value={})
        mock_queries.get_targets_at_location = AsyncMock(return_value=[])
        mock_queries.get_settlement_market = AsyncMock(return_value=[])
        mock_content = fake_location_content(SAMPLE_LOCATION, SAMPLE_DESTINATION)

        ctx = _make_context()
        with patch("movement_tools.publish_game_event", new_callable=AsyncMock):
            await _move_player_impl(
                ctx,
                destination_id="accord_market_square",
                db_mod=mock_db,
                mutations=mock_mutations,
                queries=mock_queries,
                quest_queries=mock_queries,
                relationship_queries=mock_queries,
                content=mock_content,
            )
        assert ctx.userdata.session_locations_visited == ["accord_market_square"]


class TestSessionLifecycleIntegration:
    @pytest.mark.asyncio
    async def test_metrics_accumulate_across_tools(self):
        """Exercise XP through the quest Resolve, not a removed award verb."""
        from inventory_tools import _transact_impl
        from quest_tools import _update_quest_impl

        quest = {
            "id": "test_errand",
            "name": "A Test Errand",
            "stages": [
                {"id": "first", "objective": "First", "on_complete": {"xp": 50}},
                {"id": "second", "objective": "Second", "on_complete": {"xp": 25}},
            ],
        }

        mock_db = MagicMock()
        mock_conn = MagicMock()
        mock_db.transaction = lambda: mock_txn(mock_conn)
        mock_mutations = MagicMock()
        mock_mutations.update_player_xp = AsyncMock()
        mock_mutations.add_inventory_item = AsyncMock()
        mock_mutations.set_player_quest = AsyncMock()
        mock_queries = MagicMock()
        mock_queries.get_player = AsyncMock(return_value=SAMPLE_PLAYER)
        mock_queries.get_player_inventory = AsyncMock(return_value=[SAMPLE_ITEM])
        mock_queries.get_inventory_snapshot = snapshot_query([inventory_item(**SAMPLE_ITEM)])
        mock_queries.get_player_quest = AsyncMock(return_value=quest_progress(quest["stages"], 0))
        mock_content = MagicMock()
        mock_content.get_item = AsyncMock(return_value=SAMPLE_ITEM)
        mock_content.get_quest = AsyncMock(return_value=quest)

        ctx = _make_context()

        await _update_quest_impl(
            ctx,
            "test_errand",
            1,
            db_mod=mock_db,
            mutations=mock_mutations,
            queries=mock_queries,
            quest_queries=mock_queries,
            relationship_queries=mock_queries,
            content=mock_content,
        )
        await _transact_impl(
            ctx,
            item_id="health_potion",
            delta=1,
            source="loot",
            db_mod=mock_db,
            mutations=mock_mutations,
            queries=mock_queries,
            content=mock_content,
        )
        mock_queries.get_player_quest = AsyncMock(return_value=quest_progress(quest["stages"], 1))
        await _update_quest_impl(
            ctx,
            "test_errand",
            2,
            db_mod=mock_db,
            mutations=mock_mutations,
            queries=mock_queries,
            quest_queries=mock_queries,
            relationship_queries=mock_queries,
            content=mock_content,
        )

        assert ctx.userdata.session_xp_earned == 75
        assert ctx.userdata.session_items_found == ["Health Potion"]

    @pytest.mark.asyncio
    async def test_end_session_then_summary_uses_metrics(self):
        from session_summary import generate_session_summary
        from session_tools import end_session

        ctx = _make_context()
        sd = ctx.userdata
        sd.session_xp_earned = 200
        sd.session_items_found = ["Magic Ring"]
        sd.session_quests_progressed = ["main_quest"]
        sd.record_player_metric(sd.primary_player_id, "xp_earned", 200)
        sd.record_player_metric(sd.primary_player_id, "items_found", "Magic Ring")
        sd.record_player_metric(sd.primary_player_id, "quest_progress", "main_quest")

        result = json.loads(await end_session._func(ctx, reason="leaving"))
        assert result["session_stats"]["xp_earned"] == 200

        llm_response = {
            "summary": "An epic session.",
            "key_events": ["Found the ring"],
            "decisions": [],
            "next_hooks": ["The ring glows"],
        }
        with (
            patch("session_summary._call_llm_summary", new_callable=AsyncMock, return_value=llm_response),
            patch("db_activity_queries.get_session_story_moments", new_callable=AsyncMock, return_value=[]),
        ):
            summary = await generate_session_summary(ctx.userdata, None, time.time() - 300)

        assert summary["xp_earned"] == 200
        assert summary["items_found"] == ["Magic Ring"]

    def test_cross_session_recap_reflects_saved_summary(self):
        from agent import _build_recap_instruction

        saved_summary = {
            "summary": "You defeated the shadow beast in the ruins.",
            "key_events": ["Defeated shadow beast", "Found ancient scroll", "Met the hermit"],
            "decisions": ["Allied with the hermit"],
            "next_hooks": ["The scroll hints at a hidden temple"],
        }
        recap = _build_recap_instruction(saved_summary)
        assert "shadow beast" in recap.lower()
        assert "ancient scroll" in recap.lower()
        assert "hidden temple" in recap.lower()
        assert "Allied with the hermit" in recap
