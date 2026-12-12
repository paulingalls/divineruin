"""Malformed durable patron facts refuse at their production read boundaries."""

import json
from uuid import uuid4

import pytest
from combat._helpers import _resolution_state

import db_mutations


async def test_corrupt_hostility_refuses_encounter_load(dev_db_pool):
    player_id = "player_" + uuid4().hex
    async with dev_db_pool.acquire() as conn, conn.transaction():
        state = _resolution_state(player_id=player_id, combat_id="fact_" + uuid4().hex)
        data = state.to_dict()
        data["first_hostility"] = {player_id: "hostile"}
        await db_mutations.save_combat_state(state.combat_id, data, conn=conn)
        with pytest.raises(ValueError, match="Malformed first_hostility"):
            await db_mutations.load_combat_state(state.combat_id, conn=conn)
        saved = await conn.fetchval("SELECT data FROM combat_instances WHERE combat_id=$1", state.combat_id)
        assert json.loads(saved) == data
        await conn.execute("DELETE FROM combat_instances WHERE combat_id=$1", state.combat_id)
