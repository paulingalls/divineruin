"""The SQL shortfall receipt and the Python spend adapter's translation."""

import json
from uuid import uuid4

import asyncpg
import pytest
from acceptance.seeds import seed_player

from db_mutations import add_inventory_item, consume_player_materials


async def test_material_shortfall_validates_all_before_writing(dev_db_pool: asyncpg.Pool) -> None:
    player_id = f"allocation_guard_{uuid4().hex}"
    await seed_player(dev_db_pool, player_id=player_id, location_id="fixture_quay")
    try:
        await add_inventory_item(player_id, "iron_ingot", 3, tainted=False, conn=dev_db_pool)
        await add_inventory_item(player_id, "oak_wood", 1, tainted=False, conn=dev_db_pool)
        await add_inventory_item(player_id, "oak_wood", 2, tainted=True, stolen_from="fixture_ebb", conn=dev_db_pool)
        allocation = {"iron_ingot": 1, "oak_wood": 2}
        async with dev_db_pool.acquire() as conn, conn.transaction():
            result = await conn.fetchval(
                "SELECT consume_materials($1, $2::jsonb, false)", player_id, json.dumps(allocation)
            )
        assert json.loads(result) == {"item_id": "oak_wood", "need": 2, "have": 1, "stolen_held": 2}
        with pytest.raises(
            ValueError, match=r"^consume_player_materials: allocation exceeds held quantity for oak_wood$"
        ):
            await consume_player_materials(player_id, allocation, conn=dev_db_pool)
    finally:
        await dev_db_pool.execute("DELETE FROM players WHERE player_id = $1", player_id)
