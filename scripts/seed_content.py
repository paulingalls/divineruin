"""Seed content JSON files into PostgreSQL."""

import asyncio
import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

import asyncpg

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "apps" / "agent"))

import content_removal
import release_snapshot
import seed_policy
from content_check import (
    Snapshot,
    check_tree,
    load_tree,
    validate_rows,
)
from content_release import ContentRelease, selected_release
from content_world_rows import WORLD_CATALOGS
from game_pack import game_pack_dir

from _gods_content import install_gods, parse_engine_implementations
from content_retirement import is_retired
from db_transactions import write_transaction
from guided_scene_reseed import guided_scene_refusals
from merchant_stock_reseed import drop_stale_merchant_stock, retired_merchant_refusals
from npc_moves import end_unsupported_moves
from player_projections import stamp_player_projections
from quest_stage_reseed import (
    PassedStageEdit,
    live_quest_refusals,
    lock_quest_progress,
    passed_stage_edits,
    quest_stage_refusal,
)
from world_schema import ContentSchemaError

UPSERT_SQL = """
    INSERT INTO {table} ({pk_col}, data)
    VALUES ($1, $2::jsonb)
    ON CONFLICT ({pk_col}) DO UPDATE SET data = {data}
    WHERE {stored} IS DISTINCT FROM {expected}
"""


def upsert_query(table: str, production: bool = False) -> str:
    if not re.match(r"^[a-z_]+$", table):
        raise ValueError(f"Invalid table name: {table}")
    pk_col = seed_policy.PK_COLUMN.get(table, "id")
    if seed_policy.catalog_insert_only(table, production):
        return f"INSERT INTO {table} ({pk_col}, data) VALUES ($1, $2::jsonb) ON CONFLICT ({pk_col}) DO NOTHING"
    stored = f"{table}.data"
    data = seed_policy.catalog_update_data(table, production, stored, "EXCLUDED.data")
    expected = data
    if table == "players":
        stored += (
            " #- '{hp,effective_max}' #- '{divine_favor,tier}'"
            " #- '{unlocked_spell_tiers}' #- '{admitted_spell_sources}'"
        )
        stored = (
            f"(({stored}) - 'companion'::text, "
            "COALESCE((players.data->'companion') - 'assigned_id'::text, '{}'::jsonb))"
        )
        expected = "(EXCLUDED.data - 'companion'::text, COALESCE(EXCLUDED.data->'companion', '{}'::jsonb))"
    return UPSERT_SQL.format(table=table, pk_col=pk_col, data=data, stored=stored, expected=expected)


_MISPARSED_URL = "DATABASE_URL does not parse; percent-encode reserved characters in the password"


def database_target(database_url: str) -> str:
    # A reserved character left unencoded in the password misparses the URL, and the refusal must
    # not print it: the parse's ValueError quotes what it misread (`from None` drops that from the
    # traceback), and an unencoded '/' can parse cleanly with the user read as the host, the digits
    # before the '/' as the port, and the rest of the password stranded, '@' and all, after the netloc
    # (in the path, or the query or fragment when it also holds a '?' or '#').
    try:
        parsed = urlsplit(database_url)
        port = parsed.port
    except ValueError:
        raise RuntimeError(_MISPARSED_URL) from None
    if "@" in parsed.path + parsed.query + parsed.fragment:
        raise RuntimeError(_MISPARSED_URL)
    database = parsed.path.lstrip("/")
    if not parsed.hostname or port is None or not database:
        raise RuntimeError("DATABASE_URL must include an explicit host, port, and database")
    return f"host={parsed.hostname} port={port} database={database}"


def checked_snapshot(snapshot: Snapshot | None = None) -> Snapshot:
    errors: list[str] = []
    if snapshot is None:
        snapshot, errors, notices = check_tree(game_pack_dir())
        for notice in notices:
            print(notice)
    for filename, table in seed_policy.TABLE_MAP.items():
        try:
            seed_policy.catalog_rows(snapshot, filename, table)
        except seed_policy.InvalidContent as error:
            errors.append(str(error))
    if errors:
        raise seed_policy.InvalidContent("\n".join(errors))
    return snapshot


async def world_calendar_changes(conn: asyncpg.Connection, requested: dict) -> list[str]:
    """Name each pack value that would move the stored world's calendar. Reads only."""
    raw = await conn.fetchval("SELECT data FROM world_clock WHERE id = 'world_clock'")
    if raw is None:
        return []
    stored = json.loads(raw)
    changes = []
    for field in ("epoch", "day_start_hour", "day_length_hours"):
        previous, proposed = stored[field], requested[field]
        if field == "epoch":
            unchanged = datetime.fromisoformat(previous) == datetime.fromisoformat(proposed)
        else:
            unchanged = previous == proposed
        if not unchanged:
            changes.append(f"world_clock.{field} cannot change in production: stored={previous}, requested={proposed}")
    return changes


async def production_fixture_refusal(conn: asyncpg.Connection, fixtures: list[dict]) -> str | None:
    offending = await conn.fetch(
        "SELECT player_id FROM players WHERE player_id = ANY($1::text[]) UNION "
        "SELECT player_id FROM player_map_progress WHERE player_id = ANY($1::text[]) ORDER BY player_id",
        [row["player_id"] for row in fixtures],
    )
    if offending:
        return "production fixture refusal: " + ", ".join(row["player_id"] for row in offending)
    return None


async def seed_refusals(
    conn: asyncpg.Connection,
    snapshot: Snapshot,
    edits: list[PassedStageEdit],
    *,
    production: bool,
) -> list[str]:
    refusals = []
    if production:
        refusals.extend(await world_calendar_changes(conn, snapshot["world_clock.json"]))
        if refusal := await production_fixture_refusal(conn, snapshot["players.json"]):
            refusals.append(refusal)
    if refusal := quest_stage_refusal(edits):
        refusals.append(refusal)
    quests = dict(seed_policy.catalog_rows(snapshot, "quests.json", "quests"))
    refusals.extend(await live_quest_refusals(conn, quests))
    scenes = dict(seed_policy.catalog_rows(snapshot, "scenes.json", "scenes"))
    refusals.extend(await guided_scene_refusals(conn, scenes))
    npcs = dict(seed_policy.catalog_rows(snapshot, "npcs.json", "npcs"))
    refusals.extend(await retired_merchant_refusals(conn, npcs))
    return refusals


async def seed(
    conn: asyncpg.Connection,
    *,
    production: bool = False,
    catalog_only: bool = False,
    snapshot: Snapshot | None = None,
) -> dict[str, int]:
    if snapshot is None:
        snapshot = checked_snapshot()
    if not conn.is_in_transaction():
        async with conn.transaction():
            return await seed(conn, production=production, catalog_only=catalog_only, snapshot=snapshot)
    absent = await content_removal.omitted_rows(conn, snapshot)
    cascade_relations = None
    if absent:
        cascade_relations = await content_removal.lock_removals(conn, {target.table for target in absent})
        absent = await content_removal.omitted_rows(conn, snapshot)
    removals = await content_removal.evaluate_removals(conn, absent, cascade_relations)
    if production:
        # A row lock cannot serialize two first seeds when the table is empty.
        await conn.execute("LOCK TABLE world_clock IN SHARE ROW EXCLUSIVE MODE")
    quests = dict(seed_policy.catalog_rows(snapshot, "quests.json", "quests"))
    if quests:
        await lock_quest_progress(conn, list(quests))
    edits = await passed_stage_edits(conn, quests) if quests else []
    if any(is_retired(npc) for _, npc in seed_policy.catalog_rows(snapshot, "npcs.json", "npcs")):
        # A row lock would miss a merchant's first consignment.
        await conn.execute("LOCK TABLE merchant_state IN SHARE ROW EXCLUSIVE MODE")
    refusals = await seed_refusals(conn, snapshot, edits, production=production)
    refusals.extend(refusal for removal in removals if (refusal := removal.refusal))
    if refusals:
        raise seed_policy.InvalidContent("\n".join(refusals))
    npcs = dict(seed_policy.catalog_rows(snapshot, "npcs.json", "npcs")) if "npcs.json" in snapshot else None
    locations = (
        dict(seed_policy.catalog_rows(snapshot, "locations.json", "locations"))
        if "locations.json" in snapshot
        else None
    )
    for move in await end_unsupported_moves(conn, npcs, locations):
        print(move.describe())
    await content_removal.delete_removed(conn, removals, snapshot)

    counts: dict[str, int] = {}
    for filename, table in seed_policy.TABLE_MAP.items():
        if seed_policy.catalog_is_skipped(table, catalog_only=catalog_only):
            continue
        rows = seed_policy.catalog_rows(snapshot, filename, table)
        if filename not in snapshot:
            print(f"  skip: {filename} (not found)")
            continue

        query = upsert_query(table, production or catalog_only)
        for entity_id, entity in rows:
            await conn.execute(query, entity_id, json.dumps(entity))
        counts[table] = len(rows)
        print(f"  {table}: {len(rows)} entities")

    await drop_stale_merchant_stock(conn)
    if not catalog_only:
        install_gods(
            snapshot["gods.json"],
            frozenset(row["id"] for row in snapshot["archetypes.json"]),
            parse_engine_implementations(snapshot["engine_implementations.json"]),
        )
        async with write_transaction(conn) as connection:
            if not production and "players.json" in snapshot:
                fixtures = seed_policy.catalog_rows(snapshot, "players.json", "players")
                query = upsert_query("players")
                for player_id, fixture in fixtures:
                    await connection.execute(query, player_id, json.dumps(fixture))
                counts["players"] = len(fixtures)
                print(f"  players: {len(fixtures)} entities")

            async for row in connection.cursor("SELECT player_id FROM players ORDER BY player_id FOR UPDATE"):
                await stamp_player_projections(row["player_id"], conn=connection)

    return counts


def validate_world_rows(snapshot: Snapshot, catalogs: dict[str, list[dict]]) -> list[str]:
    merged = dict(snapshot)
    for name in WORLD_CATALOGS:
        filename = f"{name}.json"
        merged[filename] = [dict(row["data"], id=row["id"]) for row in catalogs[seed_policy.TABLE_MAP[filename]]]
    errors, _ = validate_rows(merged, check_assets=False)
    return errors


async def validate(conn: asyncpg.Connection, snapshot: Snapshot | None = None) -> list[str]:
    from seed_catalogs import fetch_catalog_rows

    if snapshot is None:
        snapshot, errors = load_tree(game_pack_dir() / "content")
        if errors:
            return errors
    tables = {seed_policy.TABLE_MAP[f"{name}.json"] for name in WORLD_CATALOGS}
    return validate_world_rows(snapshot, await fetch_catalog_rows(conn, tables, seed_policy.PK_COLUMN))


async def seed_map_progress(conn: asyncpg.Connection, snapshot: Snapshot) -> None:
    """Seed fixture starting locations and connections."""
    players = snapshot["players.json"]
    locations = snapshot["locations.json"]
    location_map = {loc["id"]: loc for loc in locations}

    for player in players:
        player_id = player.get("player_id", "")
        location_id = player.get("location_id", "")
        if not player_id or not location_id:
            continue

        loc = location_map.get(location_id, {})
        exits = loc.get("exits", {})
        connections = []
        for exit_data in exits.values():
            connections.append(exit_data["destination"])

        await conn.execute(
            """
            INSERT INTO player_map_progress (player_id, location_id, data)
            VALUES ($1, $2, $3::jsonb)
            ON CONFLICT (player_id, location_id) DO NOTHING
            """,
            player_id,
            location_id,
            json.dumps({"connections": connections}),
        )
        print(f"  map_progress: {player_id} @ {location_id} (connections: {connections})")


async def main(*, selection: tuple[ContentRelease, str] | None = None) -> None:
    mode = os.environ.get("SEED_PRODUCTION", "")
    if mode not in ("", "1", "0"):
        raise ValueError("Use SEED_PRODUCTION=1 for production or SEED_PRODUCTION=0 for fixtures. Empty is local only.")
    production = mode == "1"
    print("Seed mode: " + ("production" if production else "default (fixtures enabled)"))
    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        raise RuntimeError("DATABASE_URL must be set to seed content")
    target = database_target(database_url)
    host = urlsplit(database_url).hostname
    if not mode and host not in ("localhost", "127.0.0.1", "::1"):
        raise RuntimeError(
            f"Refusing to seed remote host {host} without SEED_PRODUCTION=1 (production) or SEED_PRODUCTION=0 (fixtures)"
        )
    print(f"Target database: {target}")
    try:
        release, operator = selection or selected_release(production)
        snapshot = checked_snapshot(release.catalogs)
    except (seed_policy.InvalidContent, OSError, ValueError) as error:
        print(f"Validation FAILED: {error}")
        sys.exit(1)
    conn = await asyncpg.connect(database_url)

    try:
        async with conn.transaction(isolation="read_committed"):
            await conn.execute("SELECT public.content_release_gate(true)")
            print("Seeding content...")
            try:
                if refusal := await release_snapshot.base_refusal(conn, release):
                    raise seed_policy.InvalidContent(refusal)
                counts = await seed(conn, production=production, snapshot=snapshot)
            except seed_policy.InvalidContent as error:
                print(f"Validation FAILED: {error}")
                sys.exit(1)

            if not production:
                print("\nSeeding map progress...")
                await seed_map_progress(conn, snapshot)

            print("\nValidating...")
            errors = await validate(conn, snapshot)
            if errors:
                print(f"\nValidation FAILED ({len(errors)} error(s)):")
                for err in errors:
                    print(f"  - {err}")
                sys.exit(1)
            from seed_catalogs import validate_runtime_catalogs

            try:
                await validate_runtime_catalogs(
                    conn,
                    set(seed_policy.TABLE_MAP.values()) - seed_policy.MUTABLE_SEED_TABLES,
                    seed_policy.PK_COLUMN,
                )
            except ContentSchemaError as error:
                print(f"Validation FAILED: {error}")
                sys.exit(1)
            if not production:
                await conn.executemany(
                    "INSERT INTO public.local_release_media (key, data) VALUES ($1, $2) ON CONFLICT (key) DO NOTHING",
                    release.media.items(),
                )
            await release_snapshot.record(conn, release, operator)
        if mode != "0":
            from seed_catalogs import invalidate_content_cache

            await invalidate_content_cache()
        await release_snapshot.retire_superseded(conn)
        total = sum(counts.values())
        print(f"\nDone: {total} entities seeded to {target}, all validations passed.")
    finally:
        await conn.close()


if __name__ == "__main__":
    asyncio.run(main())
