"""Create the first relationship only after the player exists, without overwriting an existing assignment."""

from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

import db_mutations_companion
from creation_tools import finalize_character
from db_mutations_companion import insert_companion_relationship_if_absent
from session_data import CreationState, SessionData

_finalize: Any = finalize_character._func


@pytest.mark.usefixtures("dev_db_pool")
class TestInsertIfAbsentAgainstPostgres:
    """Use PostgreSQL rather than a model of its SQL semantics."""

    async def _row(self, pool, player_id):
        return await pool.fetchrow(
            "SELECT relationship_tier, session_count, affinity FROM companion_relationships "
            "WHERE player_id = $1 AND companion_id = $2",
            player_id,
            "companion_kael",
        )

    async def test_fresh_grant_creates_a_new_tier_row(self, dev_db_pool):
        player_id = "test_story003_fresh"
        await dev_db_pool.execute("DELETE FROM companion_relationships WHERE player_id = $1", player_id)
        try:
            assert await insert_companion_relationship_if_absent(player_id, "companion_kael") is True
            row = await self._row(dev_db_pool, player_id)
            assert (row["relationship_tier"], row["session_count"], row["affinity"]) == (1, 0, 0)
        finally:
            await dev_db_pool.execute("DELETE FROM companion_relationships WHERE player_id = $1", player_id)

    async def test_regrant_does_not_reset_an_accumulated_relationship(self, dev_db_pool):
        # AC3 fault injection: seed a genuinely accumulated relationship, re-run the grant.
        # Swap this writer for upsert_companion_relationship and both values reset to 0.
        player_id = "test_story003_accumulated"
        await dev_db_pool.execute("DELETE FROM companion_relationships WHERE player_id = $1", player_id)
        try:
            await dev_db_pool.execute(
                "INSERT INTO companion_relationships "
                "(player_id, companion_id, relationship_tier, session_count, affinity) "
                "VALUES ($1, 'companion_kael', 4, 12, 7)",
                player_id,
            )
            regranted = await insert_companion_relationship_if_absent(player_id, "companion_kael")
            row = await self._row(dev_db_pool, player_id)
            assert (row["relationship_tier"], row["session_count"], row["affinity"]) == (4, 12, 7)
            assert regranted is False
            count = await dev_db_pool.fetchval(
                "SELECT count(*) FROM companion_relationships WHERE player_id = $1", player_id
            )
            assert count == 1
        finally:
            await dev_db_pool.execute("DELETE FROM companion_relationships WHERE player_id = $1", player_id)


def _state(class_choice: str) -> CreationState:
    return CreationState(
        phase="identity",
        race="human",
        class_choice=class_choice,
        deity=None,
        name="Aric",
        backstory="Seeker of truth.",
    )


def _ctx(cs: CreationState) -> MagicMock:
    sd = SessionData(player_id="test_player", location_id="", room=None, creation_state=cs)
    ctx = MagicMock()
    ctx.userdata = sd
    return ctx


_PAYLOAD = {
    "character": {"name": "Aric"},
    "location": None,
    "quests": [],
    "inventory": [],
    "map_progress": [],
    "world_state": {},
}


@pytest.mark.usefixtures("stub_guided_creation_io")
class TestFinalizeAssignsCompanion:
    @pytest.fixture(autouse=True)
    def _no_spell_writes(self):
        with patch("creation_tools.character_spells.record_learned", new_callable=AsyncMock):
            yield

    @patch(
        "creation_tools.db_mutations_companion.insert_companion_relationship_if_absent",
        new_callable=AsyncMock,
        side_effect=Exception("DB hiccup"),
    )
    @patch("creation_tools.db_session_queries.get_session_init_payload", new_callable=AsyncMock)
    @patch(
        "creation_tools.db_mutations.create_player",
        new_callable=AsyncMock,
        side_effect=lambda _pid, _account, data, **_kwargs: {**data, "companion": {"assigned_id": "fixture_rook"}},
    )
    async def test_grant_failure_does_not_strand_a_created_character(self, _create, payload, grant):
        payload.return_value = _PAYLOAD
        cs = _state("mage")
        await _finalize(_ctx(cs))
        grant.assert_awaited_once()
        assert cs.phase == "complete"

    @patch("creation_tools.db_session_queries.get_session_init_payload", new_callable=AsyncMock)
    @patch(
        "creation_tools.db_mutations.create_player",
        new_callable=AsyncMock,
        side_effect=lambda _pid, _account, data, **_kwargs: {**data, "companion": {"assigned_id": "fixture_rook"}},
    )
    async def test_grant_uses_the_non_overwriting_writer(self, _create, payload):
        # Pin the seam by identity: reaching for upsert_companion_relationship here would
        # reset an existing tier/affinity (AC3), and no mock-based assertion above would notice.
        payload.return_value = _PAYLOAD
        with patch.object(db_mutations_companion, "upsert_companion_relationship", new_callable=AsyncMock) as upsert:
            with patch.object(
                db_mutations_companion, "insert_companion_relationship_if_absent", new_callable=AsyncMock
            ) as insert:
                await _finalize(_ctx(_state("mage")))
        insert.assert_awaited_once()
        upsert.assert_not_awaited()
