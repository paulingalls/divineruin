from unittest.mock import AsyncMock, MagicMock

import pytest
from _spell_casting_helpers import _cast
from livekit.agents.llm import ToolError
from sample_fixtures import make_context, make_db_mod

from spell_casting import _cast_spell_impl


class TestCastSpellFocusGate:
    async def test_unknown_player_none_raises(self):
        ctx = make_context()
        mock_db, _conn = make_db_mod()
        queries = MagicMock()
        queries.get_player = AsyncMock(return_value=None)
        queries.get_players_for_update = AsyncMock(return_value={})  # unknown player -> empty batch
        with pytest.raises(ToolError, match="Unknown player:"):
            await _cast_spell_impl(ctx, "arcane_mage_hand", db_mod=mock_db, queries_mod=queries)


class TestCastSpellRealCatalog:
    async def test_real_arcane_minor_spell_end_to_end(self):
        import spells as spells_mod

        packet, ctx, persistence, mutations, events = await _cast(
            spells_mod.get_spell("arcane_mage_hand"),
            focus=10,
            start_resonance=0,
            spells_mod=spells_mod,
            patron="fixture_wickwarden",
        )
        assert packet["resonance_generated"] == 1
        assert ctx.userdata.resonance.current == 1
        assert packet["state"] == "stable"
        assert packet["narration_cue"]  # catalog cue, non-empty
        persistence.update_player_resources.assert_awaited_once()
        mutations.update_player_resonance.assert_awaited_once()
        events.publish_resonance_changed.assert_awaited_once_with(
            ctx.userdata, resonance_track=ctx.userdata.resonance, caster_id="player_1"
        )

    async def test_real_arcane_bolt_cantrip(self):
        import spells as spells_mod

        packet, _ctx, _p, mutations, _ev = await _cast(
            spells_mod.get_spell("arcane_bolt"),
            focus=10,
            level=1,
            spells_mod=spells_mod,
            patron="fixture_wickwarden",
        )
        assert packet["resonance_generated"] == 0
        assert packet["damage_dice"] == "1d6"  # level 1
        mutations.update_player_resonance.assert_not_called()
