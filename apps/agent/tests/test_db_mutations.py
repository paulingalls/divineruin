from unittest.mock import AsyncMock

import db_mutations


class TestCreateWorkspaceRental:
    async def test_inserts_rental_and_returns_rent_id(self):
        conn = AsyncMock()
        rid = await db_mutations.create_workspace_rental("p1", "millhaven", "forge", "rental", None, conn=conn)
        assert rid.startswith("rent_")
        sql, *params = conn.execute.call_args.args
        assert "INSERT INTO workspace_rentals" in sql
        assert params == [rid, "p1", "millhaven", "forge", "rental", None]
