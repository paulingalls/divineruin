import json
from uuid import uuid4

import asyncpg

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
