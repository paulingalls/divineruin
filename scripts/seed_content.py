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

from content_check import (
    WORLD_CATALOGS,
    Snapshot,
    check_tree,
    load_tree,
    validate_rows,
)
from content_release import selected_release
from content_world_rows import WORLD_SCHEMAS
from game_pack import game_pack_dir

from _gods_content import install_gods, parse_engine_implementations
from db_transactions import write_transaction
from merchant_stock_reseed import drop_stale_merchant_stock
from player_projections import stamp_player_projections
from quest_stage_reseed import PassedStageEdit, lock_quest_progress, passed_stage_edits
from world_schema import ContentSchemaError

TABLE_MAP = {
    "prompt_world.json": "prompt_world",
    "creation_offer.json": "creation_offer",
    "world_clock.json": "world_clock",
    "unbound.json": "unbound",
    "combat_sounds.json": "combat_sounds",
    "action_sounds.json": "action_sounds",
    "regions.json": "regions",
    "cultures.json": "cultures",
    "locations.json": "locations",
    "npcs.json": "npcs",
    "items.json": "items",
    "scenes.json": "scenes",
    "quests.json": "quests",
    "factions.json": "factions",
    "lore_entries.json": "lore_entries",
    "players.json": "players",
    "npc_state.json": "npc_state",
    "encounter_templates.json": "encounter_templates",
    "loot_tables.json": "loot_tables",
    "events.json": "events",
    "gods.json": "gods",
    "ability_modules.json": "ability_modules",
    "scene_encounters.json": "scene_encounters",
    "encounter_families.json": "encounter_families",
    "engine_implementations.json": "engine_implementations",
    "voice_registry.json": "voice_registry",
    "inventory_pools.json": "inventory_pools",
    "level_progression.json": "level_progression",
    "archetypes.json": "archetypes",
    "archetype_abilities.json": "archetype_abilities",
    "archetype_milestones.json": "archetype_milestones",
    "spells.json": "spells",
    "racial_resonance_bonuses.json": "racial_resonance_bonuses",
    "mentor_variants.json": "mentor_variants",
    "role_archetypes.json": "role_archetypes",
    "settlement_templates.json": "settlement_templates",
    "companions.json": "companions",
    "training_activity_types.json": "training_activity_types",
    "training_programs.json": "training_programs",
    "errand_templates.json": "errand_templates",
    "recipes.json": "recipes",
    "materials_catalog.json": "materials_catalog",
    "quality_outcomes.json": "quality_outcomes",
    "hollowed_hallucinations.json": "hollowed_hallucinations",
    "pricing.json": "pricing",
    "gathering_nodes.json": "gathering_nodes",
    "creatures.json": "creatures",
}

UNSEEDED = frozenset({"audio_manifest.json"})
OBJECT_CATALOGS = frozenset(
    filename for filename, (_, identity) in WORLD_SCHEMAS.items() if filename in TABLE_MAP and identity is None
)
EMPTY_OBJECT_CATALOGS = frozenset({"scene_encounters.json"})
PK_COLUMN = {
    TABLE_MAP[filename]: identity
    for filename, (_, identity) in WORLD_SCHEMAS.items()
    if filename in TABLE_MAP and identity not in (None, "id")
}

MUTABLE_SEED_TABLES = frozenset({"players", "npc_state", "player_map_progress"})
GATHERING_STATE_KEYS = ("quantity", "discovered")

OBSOLETE_SEED_IDS = {"inventory_pools": ("market_general", "grimjaw_weapons", "millhaven_supplies")}
REPLACE_SEED_TABLES = frozenset({"action_sounds", "combat_sounds", "regions", "cultures", "voice_registry"})

UPSERT_SQL = """
    INSERT INTO {table} ({pk_col}, data)
    VALUES ($1, $2::jsonb)
    ON CONFLICT ({pk_col}) DO UPDATE SET data = {data}
    WHERE {stored} IS DISTINCT FROM {expected}
"""


def catalog_is_skipped(table: str, *, catalog_only: bool = False) -> bool:
    return table == "players" or (catalog_only and table in MUTABLE_SEED_TABLES)


def catalog_replaces(table: str, *, authored: bool) -> bool:
    return authored and table in REPLACE_SEED_TABLES


def catalog_insert_only(table: str, production: bool) -> bool:
    return production and table == "npc_state"


def catalog_update_data(table: str, production: bool, stored: str, incoming: str) -> str:
    if production and table == "gathering_nodes":
        state = ", ".join(f"'{key}', {stored}->'{key}'" for key in GATHERING_STATE_KEYS)
        return f"{incoming} || jsonb_build_object({state})"
    return incoming


def upsert_query(table: str, production: bool = False) -> str:
    if not re.match(r"^[a-z_]+$", table):
        raise ValueError(f"Invalid table name: {table}")
    pk_col = PK_COLUMN.get(table, "id")
    if catalog_insert_only(table, production):
        return f"INSERT INTO {table} ({pk_col}, data) VALUES ($1, $2::jsonb) ON CONFLICT ({pk_col}) DO NOTHING"
    stored = f"{table}.data"
    data = catalog_update_data(table, production, stored, "EXCLUDED.data")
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


class InvalidContent(Exception):
    pass


def catalog_rows(snapshot: Snapshot, filename: str, table: str) -> list[tuple[str, dict]]:
    entities = snapshot.get(filename)
    if filename in OBJECT_CATALOGS:
        if not isinstance(entities, dict):
            raise InvalidContent(f"{filename}: expected an object catalog")
        if not entities and filename not in EMPTY_OBJECT_CATALOGS:
            raise InvalidContent(f"{filename}: expected a nonempty object catalog")
        return [(Path(filename).stem, entities)]
    if filename not in snapshot:
        return []
    if not isinstance(entities, list):
        raise InvalidContent(f"{filename}: expected an array of entities")
    pk = PK_COLUMN.get(table, "id")
    rows = []
    for i, row in enumerate(entities):
        value = row.get(pk) if isinstance(row, dict) else None
        if not isinstance(value, str) or not value.strip():
            raise InvalidContent(f"{filename} row {i} has no {pk!r}")
        rows.append((value, row))
    return rows


def checked_snapshot(snapshot: Snapshot | None = None) -> Snapshot:
    errors: list[str] = []
    if snapshot is None:
        snapshot, errors, notices = check_tree(game_pack_dir())
        for notice in notices:
            print(notice)
    if missing := WORLD_SCHEMAS.keys() - TABLE_MAP.keys() - UNSEEDED:
        errors.append(f"Bound pack files without a seed table: {', '.join(sorted(missing))}")
    for filename, table in TABLE_MAP.items():
        try:
            catalog_rows(snapshot, filename, table)
        except InvalidContent as error:
            errors.append(str(error))
    if errors:
        raise InvalidContent("\n".join(errors))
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


def describe_quest_stage_edit(edit: PassedStageEdit) -> str:
    noun = "player" if edit.players == 1 else "players"
    return f"{edit.quest_id}/{edit.stage_id}: {edit.outcome} ({edit.players} {noun})"


def quest_stage_refusal(findings: list[PassedStageEdit]) -> str | None:
    refusals = [describe_quest_stage_edit(edit) for edit in findings if edit.outcome in {"unanswered", "removed"}]
    return "quest stage edit refusal: " + "; ".join(refusals) if refusals else None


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
    if production:
        # A row lock cannot serialize two first seeds when the table is empty.
        await conn.execute("LOCK TABLE world_clock IN SHARE ROW EXCLUSIVE MODE")
    quests = dict(catalog_rows(snapshot, "quests.json", "quests"))
    if quests:
        await lock_quest_progress(conn, list(quests))
    edits = await passed_stage_edits(conn, quests) if quests else []
    if refusals := await seed_refusals(conn, snapshot, edits, production=production):
        raise InvalidContent("\n".join(refusals))

    counts: dict[str, int] = {}
    for filename, table in TABLE_MAP.items():
        if catalog_is_skipped(table, catalog_only=catalog_only):
            continue
        rows = catalog_rows(snapshot, filename, table)
        if filename not in snapshot:
            print(f"  skip: {filename} (not found)")
            continue

        query = upsert_query(table, production or catalog_only)
        for entity_id, entity in rows:
            await conn.execute(query, entity_id, json.dumps(entity))
        if catalog_replaces(table, authored=filename in snapshot):
            pk_column = PK_COLUMN.get(table, "id")
            await conn.execute(
                f"DELETE FROM {table} WHERE {pk_column} <> ALL($1::text[])",
                [entity_id for entity_id, _ in rows],
            )
        counts[table] = len(rows)
        print(f"  {table}: {len(rows)} entities")

    for table, obsolete_ids in OBSOLETE_SEED_IDS.items():
        await conn.execute(
            f"DELETE FROM {table} WHERE {PK_COLUMN.get(table, 'id')} = ANY($1::text[])",
            obsolete_ids,
        )
    await drop_stale_merchant_stock(conn)
    if not catalog_only:
        install_gods(
            snapshot["gods.json"],
            frozenset(row["id"] for row in snapshot["archetypes.json"]),
            parse_engine_implementations(snapshot["engine_implementations.json"]),
        )
        async with write_transaction(conn) as connection:
            if not production and "players.json" in snapshot:
                fixtures = catalog_rows(snapshot, "players.json", "players")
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
        merged[filename] = [dict(row["data"], id=row["id"]) for row in catalogs[TABLE_MAP[filename]]]
    errors, _ = validate_rows(merged, check_assets=False)
    return errors


async def validate(conn: asyncpg.Connection, snapshot: Snapshot | None = None) -> list[str]:
    from seed_catalogs import fetch_catalog_rows

    if snapshot is None:
        snapshot, errors = load_tree(game_pack_dir() / "content")
        if errors:
            return errors
    tables = {TABLE_MAP[f"{name}.json"] for name in WORLD_CATALOGS}
    return validate_world_rows(snapshot, await fetch_catalog_rows(conn, tables, PK_COLUMN))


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


async def main() -> None:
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
        release, operator = selected_release(production)
        snapshot = checked_snapshot(release.catalogs)
    except (InvalidContent, OSError, ValueError) as error:
        print(f"Validation FAILED: {error}")
        sys.exit(1)
    conn = await asyncpg.connect(database_url)

    try:
        async with conn.transaction():
            print("Seeding content...")
            try:
                counts = await seed(conn, production=production, snapshot=snapshot)
            except InvalidContent as error:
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
                await validate_runtime_catalogs(conn, set(TABLE_MAP.values()) - MUTABLE_SEED_TABLES, PK_COLUMN)
            except ContentSchemaError as error:
                print(f"Validation FAILED: {error}")
                sys.exit(1)
            await conn.execute(
                "INSERT INTO content_releases (version, hash, applied_by) VALUES ($1, $2, $3)",
                release.version,
                release.hash,
                operator,
            )
        if production:
            from seed_catalogs import invalidate_content_cache

            await invalidate_content_cache()
        total = sum(counts.values())
        print(f"\nDone: {total} entities seeded to {target}, all validations passed.")
    finally:
        await conn.close()


if __name__ == "__main__":
    asyncio.run(main())
