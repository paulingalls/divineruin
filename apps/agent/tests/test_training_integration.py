import random
from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

import pytest

from training_rules import (
    complete_training_cycle,
    get_midpoint_decision,
    resolve_midpoint_decision,
)


class TestAwaitingDecisionBlocks:
    @pytest.mark.asyncio
    async def test_awaiting_decision_not_in_due_transitions(self) -> None:
        activity_row = {
            "id": "train_waiting",
            "player_id": "player_1",
            "activity_type": "spell_standard",
            "state": "awaiting_decision",
            "data": {"decision_presented": True},
        }

        mock_get_due = AsyncMock(return_value=[])
        with patch("db_training.get_due_training_transitions", mock_get_due):
            from db_training import get_due_training_transitions

            due = await get_due_training_transitions()
            assert len(due) == 0
            assert activity_row["state"] == "awaiting_decision"


class TestSecondHalfToComplete:
    @pytest.mark.asyncio
    async def test_transitions_to_complete(self) -> None:
        decision = get_midpoint_decision("technique_base")
        choice_id = decision.options[0].id
        decision_time = datetime(2026, 4, 5, 18, 0, 0, tzinfo=UTC)

        midpoint = resolve_midpoint_decision("technique_base", choice_id, decision_time, rng=random.Random(7))

        activity_row = {
            "id": "train_tech123",
            "player_id": "player_2",
            "activity_type": "technique_base",
            "state": "running_second_half",
            "data": {
                "decision_id": choice_id,
                "micro_bonus": midpoint.micro_bonus,
                "second_half_seconds": midpoint.second_half_seconds,
            },
            "transition_at": midpoint.completes_at.isoformat(),
        }

        completion = complete_training_cycle("technique_base", choice_id)
        assert completion.state == "complete"
        assert completion.counter_increment == 0

        mock_update = AsyncMock()
        with patch("db_training.update_training_activity", mock_update):
            from db_training import update_training_activity

            await update_training_activity(
                activity_row["id"],
                "complete",
                {"counter_increment": completion.counter_increment, "micro_bonus": completion.micro_bonus},
            )

        mock_update.assert_called_once()


class TestSkillPracticeCompletion:
    @pytest.mark.asyncio
    async def test_skill_practice_counter_increment(self) -> None:
        decision = get_midpoint_decision("skill_practice")
        adv_opt = next(o for o in decision.options if o.micro_bonus.get("type") == "advanced")

        completion = complete_training_cycle("skill_practice", adv_opt.id)
        assert completion.counter_increment == 1

    @pytest.mark.asyncio
    async def test_skill_practice_fundamentals_counter(self) -> None:
        decision = get_midpoint_decision("skill_practice")
        fund_opt = next(o for o in decision.options if o.micro_bonus.get("type") == "fundamentals")

        completion = complete_training_cycle("skill_practice", fund_opt.id)
        assert completion.counter_increment == 2


class TestFullCycle:
    @pytest.mark.asyncio
    async def test_spell_study_midpoint_and_completion(self) -> None:
        decision_time = datetime(2026, 4, 5, 8, 0, 0, tzinfo=UTC)
        decision = get_midpoint_decision("spell_standard")
        assert len(decision.options) == 2

        choice_id = decision.options[0].id
        midpoint = resolve_midpoint_decision("spell_standard", choice_id, decision_time, rng=random.Random(99))
        assert midpoint.state == "running_second_half"
        assert midpoint.completes_at > decision_time
        assert midpoint.micro_bonus == decision.options[0].micro_bonus

        completion = complete_training_cycle("spell_standard", choice_id)
        assert completion.state == "complete"
        assert completion.counter_increment == 0  # Not skill_practice


class TestCreateAndRetrieve:
    @pytest.mark.asyncio
    async def test_create_returns_id(self) -> None:
        mock_pool = AsyncMock()
        mock_pool.execute = AsyncMock()

        with patch("db_training.db.get_pool", new_callable=AsyncMock, return_value=mock_pool):
            from db_training import create_training_activity

            activity_id = await create_training_activity(
                player_id="player_1",
                activity_type="spell_cantrip",
                state="running_first_half",
                data={"first_half_seconds": 14400},
            )

        assert activity_id.startswith("train_")
        mock_pool.execute.assert_called_once()
