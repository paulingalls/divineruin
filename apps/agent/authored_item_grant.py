"""Persist clean inventory grants from authored content."""

from collections.abc import Iterable
from types import ModuleType

from asyncpg import Connection

import db_content_queries
import db_mutations


async def grant_authored_item(
    item_id: str,
    quantity: int,
    recipients: Iterable[str],
    *,
    conn: Connection,
    content: ModuleType = db_content_queries,
    mutations: ModuleType = db_mutations,
    require_item: bool = False,
) -> tuple[dict | None, str]:
    item = await content.get_item(item_id)
    if require_item and item is None:
        raise ValueError(f"Unknown authored item grant: {item_id!r}")
    for pid in recipients:
        await mutations.add_inventory_item(pid, item_id, quantity, tainted=False, conn=conn)
    return item, item.get("name", item_id) if item else item_id
