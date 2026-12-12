"""Restore selected combat catalog rows for public command walks."""

import json

from asyncpg import Pool
from pack_files import pack_file


async def reseed_combat_rows(pool: Pool) -> dict[str, dict]:
    sources = {}
    for filename, table in (
        ("spells.json", "spells"),
        ("creatures.json", "creatures"),
        ("encounter_templates.json", "encounter_templates"),
    ):
        rows = json.loads((pack_file(filename)).read_text())
        assert rows, f"empty committed {filename}"
        sources[table] = {row["id"]: row for row in rows}
        assert len(sources[table]) == len(rows), f"duplicate committed {filename} ids"
    async with pool.acquire() as conn:
        async with conn.transaction():
            for table, rows in sources.items():
                await conn.executemany(
                    f"INSERT INTO {table} (id, data) VALUES ($1, $2::jsonb) "
                    "ON CONFLICT (id) DO UPDATE SET data = EXCLUDED.data",
                    [(key, json.dumps(row)) for key, row in rows.items()],
                )
        for table, rows in sources.items():
            saved = {row["id"]: json.loads(row["data"]) for row in await conn.fetch(f"SELECT id, data FROM {table}")}
            assert saved and all(saved.get(key) == row for key, row in rows.items()), f"stale committed {table} content"
    return sources["encounter_templates"]
