# proof-family: inventory-crafting
"""Upgrade stored rows through the shipped migrator."""

import asyncio
import os
import shutil
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

import asyncpg

from db_mutations import add_inventory_item


@asynccontextmanager
async def _upgrade_database(postgres_container: str, tmp_path: Path, version: str):
    root = Path(__file__).resolve().parents[4]
    migrations = tmp_path / "migrations"
    migrations.mkdir()
    shutil.copy(root / "scripts/migrate.ts", tmp_path / "migrate.ts")
    for source in sorted((root / "scripts/migrations").glob("*.sql")):
        if source.name < version:
            shutil.copy(source, migrations)
    name = f"taint_upgrade_{uuid4().hex}"
    admin = await asyncpg.connect(postgres_container)
    await admin.execute(f'CREATE DATABASE "{name}"')
    dsn = urlunsplit(urlsplit(postgres_container)._replace(path=f"/{name}"))

    async def migrate() -> None:
        process = await asyncio.create_subprocess_exec(
            "bun",
            str(tmp_path / "migrate.ts"),
            env={**os.environ, "DATABASE_URL": dsn},
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        output, _ = await process.communicate()
        assert process.returncode == 0, output.decode()

    conn = None
    try:
        await migrate()
        conn = await asyncpg.connect(dsn)

        async def upgrade() -> None:
            for source in (root / "scripts/migrations").glob(f"{version}_*.sql"):
                shutil.copy(source, migrations)
            await migrate()

        yield conn, upgrade
    finally:
        if conn:
            await conn.close()
        await admin.execute(f'DROP DATABASE "{name}" WITH (FORCE)')
        await admin.close()


async def test_gods_upgrade_preserves_rows(postgres_container: str, tmp_path: Path) -> None:
    async with _upgrade_database(postgres_container, tmp_path, "109") as (conn, upgrade):
        catalog_relations = """
            SELECT table_name FROM information_schema.columns
            WHERE table_schema = 'public' AND column_name = 'god_id'
            ORDER BY table_name
        """
        (old_table,) = [row["table_name"] for row in await conn.fetch(catalog_relations)]
        assert old_table != "gods"
        quoted_table = '"' + old_table.replace('"', '""') + '"'
        await conn.execute(f"""INSERT INTO {quoted_table} (god_id, data, created_at, updated_at) VALUES
            ('first_god', '{{"name":"First"}}', '2020-01-01Z', '2020-01-02Z'),
            ('second_god', '{{"name":"Second"}}', '2021-02-01Z', '2021-02-02Z')""")
        original = await conn.fetch(f"SELECT god_id, data, created_at, updated_at FROM {quoted_table} ORDER BY god_id")

        await upgrade()

        assert [row["table_name"] for row in await conn.fetch(catalog_relations)] == ["gods"]
        assert await conn.fetch("SELECT god_id, data, created_at, updated_at FROM gods ORDER BY god_id") == original


async def test_upgrade_preserves_stacks_and_revision(postgres_container: str, tmp_path: Path) -> None:
    async with _upgrade_database(postgres_container, tmp_path, "061") as (conn, upgrade):
        await conn.execute("INSERT INTO players (player_id,data) VALUES ('a','{}'),('b','{}')")
        await conn.execute("""INSERT INTO player_inventory (player_id,item_id,data) VALUES
            ('a','rend_shard','{"quantity":2,"equipped":false}'),
            ('b','oak_wood','{"quantity":7,"current_hits":4}')""")
        original = await conn.fetch("SELECT player_id,item_id,data FROM player_inventory ORDER BY player_id")
        revisions = dict(await conn.fetch("SELECT player_id,inventory_revision FROM players ORDER BY player_id"))
        await upgrade()
        assert await conn.fetch("SELECT player_id,item_id,data FROM player_inventory ORDER BY player_id") == original
        assert await conn.fetchval("SELECT bool_and(tainted = false) FROM player_inventory") is True
        assert (
            dict(await conn.fetch("SELECT player_id,inventory_revision FROM players ORDER BY player_id")) == revisions
        )
        statements = [
            "INSERT INTO player_inventory (player_id,item_id,tainted,data) VALUES ('a','rend_shard',true,'{\"quantity\":1}')",
            "UPDATE player_inventory SET data='{\"quantity\":3}' WHERE player_id='a' AND tainted",
            "DELETE FROM player_inventory WHERE player_id='a' AND tainted",
        ]
        for index, statement in enumerate(statements, 1):
            await conn.execute(statement)
            assert (
                await conn.fetchval("SELECT inventory_revision FROM players WHERE player_id='a'")
                == revisions["a"] + index
            )
            assert (
                await conn.fetch(
                    "SELECT player_id,item_id,data FROM player_inventory WHERE NOT tainted ORDER BY player_id"
                )
                == original
            )


async def test_stolen_upgrade_preserves_legacy_rows_and_revision(postgres_container: str, tmp_path: Path) -> None:
    async with _upgrade_database(postgres_container, tmp_path, "073") as (conn, upgrade):
        await conn.execute("INSERT INTO players (player_id,data) VALUES ('a','{}')")
        await conn.execute("""INSERT INTO player_inventory (player_id,item_id,tainted,data) VALUES
            ('a','rend_shard',false,'{"quantity":2,"equipped":true,"current_hits":4}'),
            ('a','rend_shard',true,'{"quantity":7,"equipped":false,"current_hits":1}')""")
        select = "SELECT player_id,item_id,tainted,data FROM player_inventory ORDER BY tainted"
        original = await conn.fetch(select)
        revision = await conn.fetchval("SELECT inventory_revision FROM players WHERE player_id='a'")
        await upgrade()
        assert await conn.fetch(select) == original
        assert await conn.fetchval("SELECT inventory_revision FROM players WHERE player_id='a'") == revision
        assert await conn.fetchval("SELECT bool_and(stolen_from IS NULL) FROM player_inventory")

        grants = [(None, 3), ("", 11), ("thornwatch", 13), ("accord_guild", 17), (None, 5), ("thornwatch", 7)]
        for mark, quantity in grants:
            await add_inventory_item("a", "rend_shard", quantity, tainted=False, stolen_from=mark, conn=conn)
        rows = await conn.fetch("""SELECT stolen_from, (data->>'quantity')::int FROM player_inventory
            WHERE NOT tainted ORDER BY stolen_from NULLS FIRST""")
        assert [tuple(row) for row in rows] == [(None, 10), ("", 11), ("accord_guild", 17), ("thornwatch", 20)]
