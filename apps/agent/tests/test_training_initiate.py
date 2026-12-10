from unittest.mock import AsyncMock, MagicMock

import pytest
from livekit.agents.llm import ToolError
from sample_fixtures import make_context, make_db_mod, training_start_stub

from training_tools import _initiate_training_cycle_impl

pytestmark = pytest.mark.shipped_pack_pending

SAMPLE_PROGRAM = {
    "id": "combat_basics",
    "name": "Combat Fundamentals",
    "training_activity_type": "technique_base",
    "stat": "strength",
    "dc": 13,
    "mentor_id": "guildmaster_torin",
}

SAMPLE_SPELL_PROGRAM = {
    "id": "arcane_study",
    "name": "Arcane Study",
    "training_activity_type": "spell_standard",
    "stat": "intelligence",
    "skill": "arcana",
    "dc": 14,
    "mentor_id": "scholar_emris",
}


class TestInitiateTrainingCycle:
    @pytest.mark.asyncio
    async def test_invalid_program_id_format_returns_error(self):
        ctx = make_context()
        mock_db, _ = make_db_mod()
        mock_content = MagicMock()
        mock_content.get_training_program = AsyncMock()
        mock_training = MagicMock()
        mock_training.create_training_activity = AsyncMock()
        with pytest.raises(ToolError, match="program_id"):
            await _initiate_training_cycle_impl(
                ctx,
                "bad id!! has spaces",
                db_mod=mock_db,
                db_training_mod=mock_training,
                activity_mod=MagicMock(claim_activity_slot=AsyncMock(return_value="training")),
                db_content_mod=mock_content,
            )
        mock_content.get_training_program.assert_not_awaited()
        mock_training.create_training_activity.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_unknown_program_returns_error(self):
        ctx = make_context()
        mock_db, _ = make_db_mod()
        mock_content = MagicMock()
        mock_content.get_training_program = AsyncMock(return_value=None)
        mock_training = MagicMock()
        mock_training.create_training_activity = AsyncMock()
        with pytest.raises(ToolError, match="Unknown training program: nonexistent"):
            await _initiate_training_cycle_impl(
                ctx,
                "nonexistent",
                db_mod=mock_db,
                db_training_mod=mock_training,
                activity_mod=MagicMock(claim_activity_slot=AsyncMock(return_value="training")),
                db_content_mod=mock_content,
            )
        mock_training.create_training_activity.assert_not_awaited()


class TestSpellTrainingStartWall:
    @pytest.mark.parametrize(
        ("program", "spell_id", "player", "known", "message"),
        [
            pytest.param(
                SAMPLE_SPELL_PROGRAM, None, {"class": "mage", "level": 3}, [], "requires spell_id", id="missing"
            ),
            pytest.param(
                SAMPLE_SPELL_PROGRAM,
                "bad spell id!",
                {"class": "mage", "level": 3},
                [],
                "spell_id",
                id="malformed",
            ),
            pytest.param(
                SAMPLE_SPELL_PROGRAM,
                "unknown_spell",
                {"class": "mage", "level": 3},
                [],
                "Unknown spell",
                id="unknown",
            ),
            pytest.param(
                SAMPLE_SPELL_PROGRAM,
                "arcane_fireball",
                {"class": "mage", "level": 5},
                [],
                "tier",
                id="wrong-tier",
            ),
            pytest.param(
                SAMPLE_SPELL_PROGRAM,
                "arcane_hold_person",
                None,
                [],
                "Unknown player",
                id="unknown-player",
            ),
            pytest.param(
                SAMPLE_SPELL_PROGRAM,
                "arcane_hold_person",
                {"class": "mage", "level": 2},
                [],
                "unlock at level 3",
                id="locked",
            ),
            pytest.param(
                SAMPLE_SPELL_PROGRAM,
                "arcane_hold_person",
                {"class": "cleric", "level": 3},
                [],
                "cannot study",
                id="off-source",
            ),
            pytest.param(
                SAMPLE_SPELL_PROGRAM,
                "arcane_hold_person",
                {"class": "not_an_archetype", "level": 3},
                [],
                "Unknown archetype",
                id="unknown-archetype",
            ),
            # A martial has to fall out on the SOURCE check: leveling.is_spell_tier_unlocked
            # raises a bare ValueError on a non-caster archetype, so the two checks cannot be
            # reordered without this escaping the tool as something other than a ToolError.
            pytest.param(
                SAMPLE_SPELL_PROGRAM,
                "arcane_hold_person",
                {"class": "warrior", "level": 5},
                [],
                "cannot study",
                id="martial",
            ),
            pytest.param(
                SAMPLE_SPELL_PROGRAM,
                "arcane_hold_person",
                {"class": "mage", "level": 3},
                [{"spell_id": "arcane_hold_person"}],
                "already knows",
                id="already-known",
            ),
            pytest.param(
                SAMPLE_PROGRAM,
                "arcane_hold_person",
                {"class": "mage", "level": 3},
                [],
                "forbids spell_id",
                id="non-spell",
            ),
        ],
    )
    async def test_refuses_before_opening_transaction(self, program, spell_id, player, known, message):
        content = MagicMock(get_training_program=AsyncMock(return_value=program))
        queries = MagicMock(get_player=AsyncMock(return_value=player))
        library = MagicMock(get_known=AsyncMock(return_value=known))
        training = MagicMock(create_training_activity=AsyncMock())
        db_mod = MagicMock()
        db_mod.transaction.side_effect = AssertionError("transaction opened before spell validation")

        with pytest.raises(ToolError, match=message):
            await _initiate_training_cycle_impl(
                make_context(),
                program["id"],
                spell_id=spell_id,
                db_mod=db_mod,
                db_training_mod=training,
                db_content_mod=content,
                queries_mod=queries,
                character_spells_mod=library,
            )

        training.create_training_activity.assert_not_awaited()
        db_mod.transaction.assert_not_called()

    async def test_valid_spell_study_persists_spell_id(self):
        mock_db, _ = make_db_mod()
        content = MagicMock(get_training_program=AsyncMock(return_value=SAMPLE_SPELL_PROGRAM))
        queries = MagicMock(get_player=AsyncMock(return_value={"class": "mage", "level": 3}))
        library = MagicMock(get_known=AsyncMock(return_value=[]))
        training = MagicMock(
            start_cycle=training_start_stub(),
            create_training_activity=AsyncMock(return_value="train_spell"),
        )

        await _initiate_training_cycle_impl(
            make_context(),
            "arcane_study",
            spell_id="arcane_hold_person",
            db_mod=mock_db,
            db_training_mod=training,
            activity_mod=MagicMock(claim_activity_slot=AsyncMock(return_value="training")),
            db_content_mod=content,
            queries_mod=queries,
            character_spells_mod=library,
        )

        data = training.create_training_activity.await_args.kwargs["data"]
        assert data["spell_id"] == "arcane_hold_person"
        assert data["program_id"] == "arcane_study"
        assert data["skill"] == "arcana"
