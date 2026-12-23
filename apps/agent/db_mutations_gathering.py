"""Persist discovery and depletion from the gather tool."""

import asyncpg

import db


async def mark_node_discovered(node_id: str, *, conn: asyncpg.Connection | asyncpg.Pool | None = None) -> None:
    """Set a gathering node's data.discovered to true (idempotent). Once found, a node stays on
    the player's map for return visits (spec §Discovery)."""
    _conn = conn or await db.get_pool()
    await _conn.execute(
        "UPDATE public.gathering_nodes SET data = jsonb_set(data, '{discovered}', 'true'::jsonb) WHERE id = $1",
        node_id,
    )


async def deplete_node_quantity(
    node_id: str, amount: int, *, conn: asyncpg.Connection | asyncpg.Pool | None = None
) -> None:
    """Decrement the node quantity, floored at zero."""
    _conn = conn or await db.get_pool()
    await _conn.execute(
        "UPDATE public.gathering_nodes SET data = jsonb_set("
        "data, '{quantity}', to_jsonb(GREATEST(0, (data->>'quantity')::int - $2))) WHERE id = $1",
        node_id,
        amount,
    )
