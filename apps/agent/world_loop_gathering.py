"""Apply gathering-node respawns inside the world scheduler's transaction."""

import json
from datetime import datetime

import asyncpg

from aethos_clock import world_clock
from gathering_respawn import awaits_respawn, compute_node_respawn


async def run_gathering_respawn(conn: asyncpg.Connection, _since: datetime, until: datetime) -> None:
    real_day = world_clock().real_day
    # A gather may be committing the first depletion of a node that still looks full.
    rows = await conn.fetch("SELECT id, data FROM public.gathering_nodes ORDER BY id FOR UPDATE")
    for row in rows:
        data = json.loads(row["data"])
        respawn_days = data["respawn_days"]
        quantity, capacity = data["quantity"], data["capacity"]
        depleted_at = data.get("depleted_at")

        if not awaits_respawn(quantity=quantity, capacity=capacity, respawn_days=respawn_days):
            if depleted_at is not None:
                await conn.execute(
                    "UPDATE public.gathering_nodes SET data = data - 'depleted_at' WHERE id = $1",
                    row["id"],
                )
            continue
        if depleted_at is None:
            await conn.execute(
                "UPDATE public.gathering_nodes SET data = jsonb_set(data, '{depleted_at}', to_jsonb($2::text)) "
                "WHERE id = $1",
                row["id"],
                until.isoformat(),
            )
            continue

        decision = compute_node_respawn(
            quantity=quantity,
            capacity=capacity,
            respawn_days=respawn_days,
            elapsed_days=(until - datetime.fromisoformat(depleted_at)) / real_day,
        )
        if decision.restored:
            await conn.execute(
                "UPDATE public.gathering_nodes "
                "SET data = jsonb_set(data - 'depleted_at', '{quantity}', to_jsonb($2::int)) WHERE id = $1",
                row["id"],
                decision.new_quantity,
            )
