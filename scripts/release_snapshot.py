"""Record an applied release and keep its catalogs available to live sessions."""

import json

import asyncpg
import seed_policy
from content_release import ContentRelease

from release_pin import latest_content_release
from session_cap import SESSION_CAP_SECONDS


async def base_refusal(conn: asyncpg.Connection, release: ContentRelease) -> str | None:
    if release.composed_against is not None:
        newest = await latest_content_release(conn)
        if newest != release.composed_against:
            return (
                f"Rollback was composed against content release {release.composed_against}, "
                f"but the newest content release is {newest}. Compose it again."
            )
    return None


async def record(conn: asyncpg.Connection, release: ContentRelease, operator: str) -> None:
    schema = await conn.fetchval(
        """
        WITH receipt AS (
            INSERT INTO public.content_releases (version, hash, applied_by, catalogs)
            VALUES ($1, $2, $3, $4) RETURNING id
        )
        SELECT public.content_release_schema(id) FROM receipt
        """,
        release.version,
        release.hash,
        operator,
        json.dumps(release.catalogs),
    )
    await conn.execute(f"CREATE SCHEMA {schema}")
    tables = sorted(set(seed_policy.TABLE_MAP.values()) - seed_policy.MUTABLE_SEED_TABLES)
    copy_columns = await conn.fetch(
        """
        SELECT relname, string_agg(quote_ident(attname), ', ' ORDER BY attnum) AS columns
        FROM pg_attribute JOIN pg_class ON attrelid = pg_class.oid
        WHERE relnamespace = 'public'::regnamespace AND relname = ANY($1::text[])
          AND attnum > 0 AND NOT attisdropped AND attgenerated = ''
        GROUP BY relname
        """,
        tables,
    )
    writable = {row["relname"]: row["columns"] for row in copy_columns}
    for table in tables:
        columns = writable[table]
        await conn.execute(f"CREATE TABLE {schema}.{table} (LIKE public.{table} INCLUDING ALL)")
        await conn.execute(
            f"INSERT INTO {schema}.{table} ({columns}) OVERRIDING SYSTEM VALUE SELECT {columns} FROM public.{table}"
        )


async def retire_superseded(conn: asyncpg.Connection) -> None:
    expired = await conn.fetch(
        """
        SELECT id, public.content_release_schema(id) AS snapshot_schema
        FROM (
            SELECT id, lead(applied_at) OVER (ORDER BY id) AS superseded_at
            FROM public.content_releases
        ) AS history
        WHERE superseded_at < clock_timestamp() - make_interval(secs => $1)
          AND to_regnamespace(public.content_release_schema(id)) IS NOT NULL
        ORDER BY id
        """,
        SESSION_CAP_SECONDS,
    )
    # PostgreSQL holds the table and index locks for every dropped schema until commit.
    for release in expired:
        async with conn.transaction():
            if await conn.fetchval("SELECT public.try_retire_content_snapshot($1)", release["id"]):
                await conn.execute(f"DROP SCHEMA IF EXISTS {release['snapshot_schema']} CASCADE")
