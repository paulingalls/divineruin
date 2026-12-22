import json
from unittest.mock import AsyncMock
from uuid import uuid4

import asyncpg

import db_content_queries
import db_mutations_gathering


async def test_decrements_quantity_floored_at_zero(dev_db_pool: asyncpg.Pool) -> None:
    node_id = f"gather_floor_{uuid4().hex}"
    await dev_db_pool.execute(
        "INSERT INTO public.gathering_nodes (id, data) VALUES ($1, $2)", node_id, json.dumps({"quantity": 1})
    )
    try:
        await db_mutations_gathering.deplete_node_quantity(node_id, 2, conn=dev_db_pool)
        quantity = await dev_db_pool.fetchval(
            "SELECT (data->>'quantity')::int FROM public.gathering_nodes WHERE id = $1", node_id
        )
        assert quantity == 0
    finally:
        await dev_db_pool.execute("DELETE FROM public.gathering_nodes WHERE id = $1", node_id)


class TestGetGatheringNodesAtLocation:
    async def test_queries_by_location_id_and_parses_rows(self):
        pool = AsyncMock()
        pool.fetch.return_value = [
            {"id": "n1", "data": json.dumps({"location_id": "loc_a", "node_type": "ore_vein", "quantity": 3})},
            {"id": "n2", "data": json.dumps({"location_id": "loc_a", "node_type": "herb_garden", "quantity": 0})},
        ]
        out = await db_content_queries.get_gathering_nodes_at_location("loc_a", pool=pool)
        sql, *params = pool.fetch.call_args.args
        assert "FROM gathering_nodes" in sql
        assert "data->>'location_id'" in sql
        assert params == ["loc_a"]
        assert out == [
            {"id": "n1", "location_id": "loc_a", "node_type": "ore_vein", "quantity": 3},
            {"id": "n2", "location_id": "loc_a", "node_type": "herb_garden", "quantity": 0},
        ]
