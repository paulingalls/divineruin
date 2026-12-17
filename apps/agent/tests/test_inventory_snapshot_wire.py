"""Refuse a database projection that drops its inventory revision."""

from uuid import uuid4

import pytest

from inventory_refresh import inventory_payload


async def test_inventory_payload_names_missing_revision(dev_db_pool) -> None:
    owner = f"wire-revision-{uuid4()}"
    async with dev_db_pool.acquire() as conn:
        transaction = conn.transaction()
        await transaction.start()
        try:
            await conn.execute("INSERT INTO players(player_id,data) VALUES($1,'{}')", owner)
            await conn.execute("ALTER FUNCTION inventory_snapshot(text) RENAME TO intact_inventory_snapshot")
            await conn.execute(
                """CREATE FUNCTION inventory_snapshot(text) RETURNS jsonb LANGUAGE sql STABLE
                AS $$ SELECT intact_inventory_snapshot($1) - 'inventory_revision' $$"""
            )
            with pytest.raises(ValueError, match=r"wire/inventory_snapshot\.schema\.json: .* /inventory_revision:"):
                await inventory_payload(owner, conn=conn)
        finally:
            await transaction.rollback()
