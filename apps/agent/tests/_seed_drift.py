"""Refresh authored catalog rows on the checkout-owned development database."""

import io
import json
import sys
from contextlib import redirect_stdout
from pathlib import Path

import asyncpg
from pack_files import pack_file

from gathering_state_fields import GATHERING_STATE_KEYS

_SCRIPTS_DIR = Path(__file__).resolve().parents[3] / "scripts"
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))
import seed_content  # type: ignore[import-not-found]  # noqa: E402
import seed_policy  # type: ignore[import-not-found]  # noqa: E402
from content_world_rows import EMPTY_ROW_CATALOGS  # type: ignore[import-not-found]  # noqa: E402


def _authored_catalogs() -> dict[str, str]:
    catalogs = {}
    for filename, table in seed_policy.TABLE_MAP.items():
        if table in seed_policy.MUTABLE_SEED_TABLES:
            continue
        try:
            source = json.loads((pack_file(filename)).read_text(encoding="utf-8"))
            rows = seed_policy.catalog_rows({filename: source}, filename, table)
        except (OSError, ValueError, seed_policy.InvalidContent) as error:
            raise ValueError(f"{table} ({filename}): {error}") from error
        ids = [pk for pk, _ in rows]
        if (not rows and table not in EMPTY_ROW_CATALOGS) or len(set(ids)) != len(ids):
            raise ValueError(f"{table} ({filename}): expected catalog rows with unique ids")
        catalogs[table] = json.dumps([{"id": pk, "data": data} for pk, data in rows])
    if not catalogs:
        raise ValueError("Seed catalog has no authored tables")
    return catalogs


async def _drifted_tables(conn: asyncpg.Connection, catalogs: dict[str, str]) -> list[str]:
    drifted = []
    for table, source in catalogs.items():
        pk_column = seed_policy.PK_COLUMN.get(table, "id")
        state_keys = GATHERING_STATE_KEYS if table == "gathering_nodes" else ()
        # Use the same JSONB equality as the seeder's upsert.
        try:
            differs = await conn.fetchval(
                f"""
                SELECT EXISTS (
                    SELECT FROM jsonb_array_elements($1::jsonb) AS authored(entry)
                    LEFT JOIN {table} AS stored ON stored.{pk_column} = authored.entry->>'id'
                    WHERE (stored.data - $2::text[]) IS DISTINCT FROM ((authored.entry->'data') - $2::text[])
                ) OR (
                    (SELECT count(*) FROM {table}) <> jsonb_array_length($1::jsonb)
                )
                """,
                source,
                state_keys,
            )
        except asyncpg.PostgresError as error:
            raise RuntimeError(f"Could not compare seeded catalog table {table}: {error}") from error
        if differs:
            drifted.append(table)
    return drifted


async def refresh_seeded_catalog(database_url: str) -> None:
    catalogs = _authored_catalogs()
    conn = await asyncpg.connect(database_url)
    try:
        drifted = await _drifted_tables(conn, catalogs)
        if not drifted:
            return
        names = ", ".join(drifted)
        print(f"Seed catalog drift: {names}")
        async with conn.transaction(isolation="read_committed"):
            await conn.execute("SELECT public.content_release_gate(true)")
            try:
                with redirect_stdout(io.StringIO()):
                    await seed_content.seed(conn, catalog_only=True)
                errors = await seed_content.validate(conn)
                if errors:
                    raise seed_policy.InvalidContent("\n".join(errors))
            except (seed_policy.InvalidContent, ValueError, asyncpg.PostgresError) as error:
                raise RuntimeError(f"Seed catalog refresh failed ({names}): {error}") from error
            remaining = await _drifted_tables(conn, catalogs)
            if remaining:
                raise RuntimeError(f"Seed catalog still differs after refresh: {', '.join(remaining)}")
        from seed_catalogs import invalidate_content_cache  # type: ignore[import-not-found]

        await invalidate_content_cache()
    finally:
        await conn.close()
