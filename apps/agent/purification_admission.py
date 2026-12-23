"""Check that a new purification can produce its clean item."""

import asyncpg

import db_content_queries
from content_retirement import is_retired
from inventory_allocation import purification_output


async def require_purification_output(conn: asyncpg.Connection, item_id: str) -> None:
    output_id = purification_output(item_id)
    if output_id != item_id:
        output = await db_content_queries.get_item(output_id, conn=conn)
        if output is None:
            raise ValueError(f"Purification produces unknown item '{output_id}'.")
        if is_retired(output):
            raise ValueError(f"Purification produces retired item '{output_id}'.")
