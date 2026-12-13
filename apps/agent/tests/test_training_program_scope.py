import json
from unittest.mock import AsyncMock, MagicMock

import pytest
from livekit.agents.llm import ToolError
from sample_fixtures import make_context

import db_training
from leveling import SPELL_TIERS
from training_tools import _query_training_programs_impl

pytestmark = pytest.mark.shipped_pack_pending


@pytest.fixture(autouse=True)
def training_activity_read(monkeypatch):
    monkeypatch.setattr(db_training, "get_player_active_training_activities", AsyncMock(return_value=[]))


ORDINARY_PROGRAM = {
    "id": "combat_basics",
    "name": "Combat Fundamentals",
    "training_activity_type": "technique_base",
}


def _spell_programs() -> list[dict[str, str]]:
    return [
        {
            "id": f"{tier}_study",
            "name": f"{tier.title()} Study",
            "training_activity_type": f"spell_{tier}",
        }
        for tier in sorted(SPELL_TIERS)
    ]


def _dependencies(*, programs=None, player=None, known=None):
    programs = programs or [*_spell_programs(), ORDINARY_PROGRAM]
    content = MagicMock()
    content.list_training_programs = AsyncMock(return_value=programs)
    content.get_training_program = AsyncMock(
        side_effect=lambda program_id: next(row for row in programs if row["id"] == program_id)
    )
    queries = MagicMock(get_player=AsyncMock(return_value=player))
    library = MagicMock(
        get_known=AsyncMock(return_value=known or []),
        list_learning_progress=AsyncMock(return_value=[]),
    )
    return content, queries, library


class TestQueryTrainingPrograms:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("player", [{}, {"class": "warrior", "level": 5}], ids=["onboarding", "martial"])
    async def test_non_caster_gets_every_program_with_empty_spell_choices(self, player):
        content, queries, library = _dependencies(player=player)
        result = json.loads(
            await _query_training_programs_impl(
                make_context(),
                db_content_mod=content,
                queries_mod=queries,
                character_spells_mod=library,
            )
        )
        rows = {row["id"]: row for row in result["programs"]}
        assert rows[ORDINARY_PROGRAM["id"]] == ORDINARY_PROGRAM
        for program in _spell_programs():
            assert rows[program["id"]] == {**program, "studiable_spell_ids": []}

    @pytest.mark.asyncio
    async def test_returns_persisted_spell_learning_progress(self):
        content, queries, library = _dependencies(player={"class": "mage", "level": 3})
        library.list_learning_progress.return_value = [
            {"spell_id": "arcane_hold_person", "cycles_completed": 1, "cycles_required": 3}
        ]
        result = json.loads(
            await _query_training_programs_impl(
                make_context(),
                db_content_mod=content,
                queries_mod=queries,
                character_spells_mod=library,
            )
        )
        assert result["spell_learning_progress"] == library.list_learning_progress.return_value
        library.list_learning_progress.assert_awaited_once_with("player_1")

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("player", "message"),
        [(None, "Unknown player"), ({"class": "not_an_archetype", "level": 3}, "Unknown archetype")],
    )
    async def test_missing_player_or_unknown_class_fails_loud(self, player, message):
        content, queries, library = _dependencies(player=player)
        with pytest.raises(ToolError, match=message):
            await _query_training_programs_impl(
                make_context(),
                db_content_mod=content,
                queries_mod=queries,
                character_spells_mod=library,
            )
