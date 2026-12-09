import random
import tempfile
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from claim_stack_helpers import patch_claim_stack

from async_rules import resolve_crafting
from async_worker import _resolve_single_activity, resolve_due_activities
from dialogue_parser import Segment

# The companion-errand pipeline drives async_worker -> companion_relationship_queries
# cached_effective_rank/apply_errand_affinity (DB). Opt into the narrow stub (story-007).
pytestmark = pytest.mark.usefixtures("stub_companion_errand_affinity_io")

SAMPLE_PLAYER = {
    "divine_favor": {"patron": "valdris", "level": 0, "max": 100},
    "name": "Aldric",
    "level": 3,
    "class": "warrior",
    "attributes": {
        "strength": 14,
        "dexterity": 12,
        "constitution": 13,
        "intelligence": 10,
        "wisdom": 11,
        "charisma": 8,
    },
    "proficiencies": ["athletics", "arcana"],
    "companion": {
        "id": "companion_kael",
        "name": "Kael",
        "relationship_tier": 2,
        "attributes": {
            "strength": 15,
            "dexterity": 13,
            "constitution": 14,
            "intelligence": 10,
            "wisdom": 12,
            "charisma": 11,
        },
    },
}


@pytest.fixture(autouse=True)
def _stub_crafting_pool_reads():
    """Keep these pipeline tests off the real pool (db.get_pool needs DATABASE_URL).
    A random-roll Failure writes the story-006 counter, covered by
    test_crafting_skill_counter.py. A Success reads the catalog to decide whether
    to offer `sell`, covered by test_common_bond_crafting.py."""
    with (
        patch("async_worker.db_mutations.increment_crafting_skill_counter", new_callable=AsyncMock),
        patch(
            "crafting_resolution.get_item",
            new_callable=AsyncMock,
            return_value={"type": "weapon", "rarity": "common", "value_base": 13},
        ),
        patch(
            "crafting_resolution.get_economy_pricing",
            new_callable=AsyncMock,
            return_value={"crafted_sale_rate": 0.8, "silver_per_gold": 10},
        ),
    ):
        yield


class TestFullPipeline:
    @pytest.mark.asyncio
    async def test_crafting_e2e(self):
        activity = {
            "id": "activity_e2e_craft",
            "player_id": "player_1",
            "status": "in_progress",
            "activity_type": "crafting",
            "parameters": {
                "recipe_id": "iron_sword",
                "result_item_id": "iron_sword",
                "result_item_name": "Iron Sword",
                "required_materials": ["iron_ingot", "leather_strip"],
                "skill": "arcana",
                "dc": 13,
                "npc_id": "grimjaw_blacksmith",
                "workspace_required": "forge",
                "workspace_access": ["field", "forge"],
                "crafting_tier": "expert",
                "tainted_materials": False,
            },
            "resolve_at": "2025-01-01T00:00:00Z",
        }

        update_calls = []

        async def mock_update(activity_id, updates, **kwargs):
            update_calls.append((activity_id, updates))

        async def mock_mark_resolved(activity_id, updates, _conn):
            update_calls.append((activity_id, updates))

        _conn, txn_p, get_p, claim_p, revert_p = patch_claim_stack(activity)
        with tempfile.TemporaryDirectory() as tmpdir:
            with (
                txn_p,
                get_p,
                claim_p,
                revert_p,
                patch("async_worker.db_queries.get_player", new_callable=AsyncMock, return_value=SAMPLE_PLAYER),
                patch("crafting_resolution.get_recipe", new_callable=AsyncMock, return_value={"category": "weapon"}),
                patch(
                    "crafting_resolution.get_quality_outcomes",
                    new_callable=AsyncMock,
                    return_value={
                        "id": "weapon",
                        "bonus_properties": [{"id": "keen_edge", "name": "Keen Edge", "description": "It hums."}],
                        "flaws": [{"id": "dull_bite", "name": "Dull Bite", "description": "It drags."}],
                    },
                ),
                patch(
                    "async_worker.generate_activity_narration",
                    new_callable=AsyncMock,
                    return_value=(
                        [
                            Segment(
                                "GRIMJAW_BLACKSMITH", "stern", "The blade holds true. A fine piece of work, recruit."
                            ),
                            Segment("DM_NARRATOR", "neutral", "The iron sword gleams."),
                        ],
                        "The blade holds true. A fine piece of work, recruit. The iron sword gleams.",
                        "Grimjaw approves of the finished blade.",
                    ),
                ),
                patch(
                    "async_worker.synthesize_segments", new_callable=AsyncMock, return_value="activity_e2e_craft.mp3"
                ),
                patch("async_worker.db_mutations.update_activity", side_effect=mock_update),
                patch("async_worker.mark_resolved", side_effect=mock_mark_resolved),
                patch("async_worker.AUDIO_DIR", tmpdir),
                patch(
                    "async_worker.generate_notification_hook",
                    new_callable=AsyncMock,
                    return_value="Your blade is ready.",
                ),
                patch("async_worker.send_push_notification", new_callable=AsyncMock),
            ):
                await _resolve_single_activity(activity)

        assert len(update_calls) == 2
        cache_id, cached = update_calls[0]
        assert cache_id == "activity_e2e_craft"
        assert cached["narration_text"] is not None
        assert any("GRIMJAW" in seg["character"].upper() for seg in cached["narration_segments"])
        assert cached["narration_summary"] is not None
        assert isinstance(cached["narration_segments"], list)
        assert cached["outcome"]["tier"] in ("exceptional", "success", "partial", "failure")
        assert len(cached["decision_options"]) >= 2
        _, resolved = update_calls[1]
        assert resolved["status"] == "resolved"
        assert resolved["narration_audio_url"] == "/api/audio/activity_e2e_craft.mp3"

    @pytest.mark.asyncio
    async def test_companion_errand_e2e(self):
        activity = {
            "id": "activity_e2e_errand",
            "player_id": "player_1",
            "status": "in_progress",
            "activity_type": "companion_errand",
            "parameters": {
                "errand_type": "scout",
                "destination": "millhaven",
                "dc": 12,
            },
            "resolve_at": "2025-01-01T00:00:00Z",
        }

        update_calls = []

        async def mock_update(activity_id, updates, **kwargs):
            update_calls.append((activity_id, updates))

        async def mock_mark_resolved(activity_id, updates, _conn):
            update_calls.append((activity_id, updates))

        _conn, txn_p, get_p, claim_p, revert_p = patch_claim_stack(activity)
        with (
            txn_p,
            get_p,
            claim_p,
            revert_p,
            patch("async_worker.db_queries.get_player", new_callable=AsyncMock, return_value=SAMPLE_PLAYER),
            patch(
                "errand_resolution.db_content_queries.get_location",
                new_callable=AsyncMock,
                return_value={"danger_level": 0},
            ),
            patch(
                "async_worker.generate_activity_narration",
                new_callable=AsyncMock,
                return_value=(
                    [Segment("COMPANION_KAEL", "neutral", "Found tracks north.")],
                    "Found tracks north.",
                    "Kael discovers tracks heading north.",
                ),
            ),
            patch("async_worker.synthesize_segments", new_callable=AsyncMock, return_value="activity_e2e_errand.mp3"),
            patch("async_worker.db_mutations.update_activity", side_effect=mock_update),
            patch("async_worker.mark_resolved", side_effect=mock_mark_resolved),
            patch("async_worker.generate_notification_hook", new_callable=AsyncMock, return_value="Kael returns."),
            patch("async_worker.send_push_notification", new_callable=AsyncMock),
        ):
            await _resolve_single_activity(activity)

        assert len(update_calls) == 2
        cached = update_calls[0][1]
        assert cached["outcome"]["errand_type"] == "scout"
        assert "information_gained" in cached["outcome"]
        resolved = update_calls[1][1]
        assert resolved["status"] == "resolved"
        assert "narrative_context" in cached["outcome"]

    @pytest.mark.asyncio
    async def test_batch_resolution(self):
        activities = [
            {
                "id": f"activity_batch_{i}",
                "player_id": "player_1",
                "status": "in_progress",
                "activity_type": "crafting",
                "parameters": {
                    "recipe_id": "iron_sword",
                    "result_item_id": "iron_sword",
                    "result_item_name": "Iron Sword",
                    "required_materials": [],
                    "skill": "arcana",
                    "dc": 13,
                },
                "resolve_at": "2025-01-01T00:00:00Z",
            }
            for i in range(3)
        ]

        with (
            patch(
                "async_worker.db_activity_queries.get_due_activities", new_callable=AsyncMock, return_value=activities
            ),
            patch("async_worker._resolve_single_activity", new_callable=AsyncMock) as mock_resolve,
            patch("async_worker._backfill_progress_snippets", new_callable=AsyncMock),
            patch("async_worker.generate_world_news", new_callable=AsyncMock),
        ):
            count = await resolve_due_activities()

        assert count == 3
        assert mock_resolve.await_count == 3


class TestSoftTimerVariance:
    def test_crafting_outcomes_vary(self):
        params = {
            "recipe_id": "iron_sword",
            "result_item_id": "iron_sword",
            "result_item_name": "Iron Sword",
            "required_materials": ["iron_ingot"],
            "skill": "arcana",
            "dc": 13,
            "workspace_required": "forge",
            "tainted_materials": False,
        }
        tiers = set()
        for seed in range(100):
            result = resolve_crafting(
                SAMPLE_PLAYER,
                params,
                workspace_access=["field", "forge"],
                crafting_tier="expert",
                rng=random.Random(seed),
            )
            tiers.add(result.tier)

        assert len(tiers) >= 3, f"Only got {len(tiers)} tiers: {tiers}"


class TestCostVerification:
    @pytest.mark.asyncio
    async def test_narration_token_budget(self):
        # Mock Anthropic tool_use response with realistic token counts
        # Note: MagicMock(name=...) sets the mock's repr name, not an attribute,
        # so we use spec=[] and set attributes directly.
        mock_content = MagicMock(spec=[])
        mock_content.type = "tool_use"
        mock_content.name = "narration_result"
        mock_content.input = {
            "segments": [
                {"character": "GRIMJAW_BLACKSMITH", "emotion": "stern", "text": "The blade holds. Not bad, recruit."},
            ],
            "summary": "Grimjaw approves of the finished blade.",
        }
        mock_response = MagicMock()
        mock_response.content = [mock_content]
        mock_response.usage = MagicMock()
        mock_response.usage.input_tokens = 180  # typical
        mock_response.usage.output_tokens = 150  # typical

        from narration import generate_activity_narration

        activity_data = {"activity_type": "crafting"}
        outcome = {
            "tier": "success",
            "narrative_context": {
                "tier": "success",
                "roll": 18,
                "total": 22,
                "dc": 13,
                "skill": "athletics",
                "recipe_name": "Iron Sword",
                "bonus_property": None,
                "flaw": None,
                "npc_id": "grimjaw_blacksmith",
            },
            "decision_options": [
                {"id": "keep", "label": "Keep the item"},
                {"id": "sell", "label": "Sell it"},
            ],
        }

        with patch("narration._client.messages.create", new_callable=AsyncMock, return_value=mock_response):
            segments, narration_text, summary = await generate_activity_narration(outcome, SAMPLE_PLAYER, activity_data)

        assert len(segments) >= 1
        assert isinstance(narration_text, str)
        assert isinstance(summary, str)

        input_cost = mock_response.usage.input_tokens * 0.80 / 1_000_000
        output_cost = mock_response.usage.output_tokens * 4.0 / 1_000_000
        total_cost = input_cost + output_cost
        assert total_cost < 0.005, f"Cost too high: ${total_cost:.6f}"
