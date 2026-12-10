"""Only revival fetches and validates a target row; other explicit targets may name objects or areas."""

import json

import pytest
from livekit.agents.llm import ToolError

import character_spells
import spell_casting

pytestmark = pytest.mark.shipped_pack_pending


class TestRevivifyTargetRerouteE2E:
    @pytest.mark.asyncio
    async def test_revival_refused_on_hollow_killed_target_allowed_on_living(self, dev_db_pool):
        from session_data import SessionData

        pool = dev_db_pool
        caster_id, corpse_id, ally_id = "m11_caster", "m11_corpse", "m11_ally"
        rows = {
            caster_id: {"player_id": caster_id, "class": "cleric", "level": 5, "focus": {"current": 10, "max": 10}},
            corpse_id: {"player_id": corpse_id, "class": "warrior", "level": 5, "hollow_killed": True},
            ally_id: {"player_id": ally_id, "class": "scout", "level": 4},
        }
        for pid, data in rows.items():
            await pool.execute("DELETE FROM players WHERE player_id = $1", pid)
            await pool.execute("INSERT INTO players (player_id, data) VALUES ($1, $2::jsonb)", pid, json.dumps(data))
        await character_spells.record_learned(caster_id, "divine_revivify", "discovery", conn=pool)
        session = SessionData(player_id=caster_id, location_id="accord_guild_hall", room=None)
        try:
            with pytest.raises(ToolError, match="Hollow-killed"):
                await spell_casting._resolve_cast(session, "divine_revivify", conn=pool, target_id=corpse_id)
            result = await spell_casting._resolve_cast(session, "divine_revivify", conn=pool, target_id=ally_id)
            assert result.packet["target_id"] == ally_id
        finally:
            for pid in rows:
                await pool.execute("DELETE FROM players WHERE player_id = $1", pid)
