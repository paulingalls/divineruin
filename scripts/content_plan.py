"""Forecast production catalog mutations against one read-only world snapshot."""

import json
import os
from dataclasses import dataclass

import asyncpg
from content_check import Snapshot
from content_holdings import Impact, Target, player_impacts
from content_release import ContentRelease
from content_removal import compares_omissions, evaluate_removals
from operator_database import database_target
from release_snapshot import base_refusal
from seed_catalogs import validate_runtime_rows
from seed_content import (
    checked_snapshot,
    seed_refusals,
    validate_world_rows,
)
from seed_policy import (
    MUTABLE_SEED_TABLES,
    PK_COLUMN,
    TABLE_MAP,
    InvalidContent,
    catalog_insert_only,
    catalog_is_skipped,
    catalog_rows,
    catalog_update_data,
)

from content_retirement import is_retired
from npc_moves import ended_moves
from quest_stage_reseed import describe_quest_stage_edit, passed_stage_edits


@dataclass(frozen=True)
class Change:
    table: str
    id: str
    action: str
    fields: list[str]

    @property
    def target(self) -> Target:
        return Target(self.table, self.id)


async def project_catalog(
    conn: asyncpg.Connection, snapshot: Snapshot, filename: str, table: str
) -> list[asyncpg.Record]:
    pk = PK_COLUMN.get(table, "id")
    update = (
        "stored.data"
        if catalog_insert_only(table, True)
        else catalog_update_data(table, True, "stored.data", "requested.data")
    )
    return await conn.fetch(
        f"""
        WITH requested AS (
            SELECT * FROM jsonb_to_recordset($1::jsonb) AS r(id text, data jsonb)
        ), projected AS (
            SELECT COALESCE(stored.{pk}, requested.id) AS id,
                   stored.data AS previous,
                   requested.id IS NULL AS absent,
                   CASE
                       WHEN stored.{pk} IS NULL THEN requested.data
                       WHEN requested.id IS NULL THEN stored.data
                       ELSE {update}
                   END AS data
            FROM {table} AS stored FULL JOIN requested ON stored.{pk} = requested.id
        )
        SELECT id, previous, absent, data, ARRAY(
            SELECT key FROM (
                SELECT jsonb_object_keys(previous) AS key
                UNION
                SELECT jsonb_object_keys(data) AS key
            ) AS fields
            WHERE previous->key IS DISTINCT FROM data->key ORDER BY key
        ) AS fields
        FROM projected ORDER BY id
        """,
        json.dumps([{"id": identity, "data": data} for identity, data in catalog_rows(snapshot, filename, table)]),
    )


def changed_stages(quest_id: str, previous: dict, current: dict | None) -> list[Target]:
    stages = {stage["id"]: stage for stage in current["stages"]} if current else {}
    return [Target("quests", quest_id, stage["id"]) for stage in previous["stages"] if stage != stages.get(stage["id"])]


async def collect(conn: asyncpg.Connection, release: ContentRelease) -> str:
    snapshot = release.catalogs
    if await conn.fetchval("SELECT to_regclass('content_releases')") is None:
        raise ValueError("content_releases table is missing. Apply the database migrations before planning.")

    changes: list[Change] = []
    stages: list[Target] = []
    projected: dict[str, list[dict]] = {}
    absent_rows: dict[Target, str] = {}
    for filename, table in sorted(TABLE_MAP.items(), key=lambda item: item[1]):
        if catalog_is_skipped(table):
            continue
        rows = await project_catalog(conn, snapshot, filename, table)
        projected[table] = []
        for row in rows:
            identity, previous, absent, data, fields = row
            if absent and compares_omissions(table, authored=filename in snapshot):
                absent_rows[Target(table, identity)] = previous
                if table == "quests":
                    stages.extend(changed_stages(identity, json.loads(previous), None))
                continue
            if data is not None:
                projected[table].append({"id": identity, "data": json.loads(data)})
            if previous is None and data is not None:
                changes.append(Change(table, identity, "added", []))
            elif fields:
                action = (
                    "retired" if is_retired(json.loads(data)) and not is_retired(json.loads(previous)) else "changed"
                )
                changes.append(Change(table, identity, action, fields))
            else:
                continue
            if table == "quests" and previous is not None:
                stages.extend(
                    changed_stages(
                        identity,
                        json.loads(previous),
                        json.loads(data),
                    )
                )

    quests = dict(catalog_rows(snapshot, "quests.json", "quests"))
    edits = await passed_stage_edits(conn, quests)
    refusals = await seed_refusals(conn, snapshot, edits, production=True)
    if refusal := await base_refusal(conn, release):
        refusals.append(refusal)
    removals = await evaluate_removals(conn, absent_rows)
    refusals.extend(refusal for removal in removals if (refusal := removal.refusal))
    if not refusals:
        refusals.extend(validate_world_rows(snapshot, projected))
    if not refusals:
        try:
            await validate_runtime_rows(
                {table: rows for table, rows in projected.items() if table not in MUTABLE_SEED_TABLES}
            )
        except ValueError as error:
            refusals.append(str(error))

    targets = [change.target for change in changes if change.action != "added"]
    impacts = await player_impacts(conn, [*targets, *stages])
    cascades = {}
    for removal in removals:
        target = removal.target
        changes.append(Change(target.table, target.id, "refused" if removal.refusal else "removed", []))
        impacts[target] = removal.impact
        if removal.cascades:
            cascades[target] = removal.cascades
    changes.sort(key=lambda change: change.target)

    lines = [f"Release {release.version} ({release.hash})"]
    if refusals:
        lines.append("Production seed would refuse this release and write nothing:")
        lines.extend(f"  - {refusal}" for refusal in refusals)
    if changes:
        lines.append("Proposed catalog changes:" if refusals else "Catalog changes:")
    else:
        lines.append("No catalog changes.")
    lines.extend(change_lines(changes, impacts, cascades))
    choices = [edit for edit in edits if not edit.refused]
    if stages or choices:
        lines.append("Quest stages:")
        for target in sorted(stages):
            lines.append(f"  {target.id}/{target.stage}: {describe_impact(impacts.get(target))}")
        lines.extend(f"  {describe_quest_stage_edit(edit)}" for edit in choices)
    lines.append("Seed side effects: merchant shelf pruning and player projection stamping.")
    npc_rows = {row["id"]: row["data"] for row in projected["npcs"]}
    location_rows = {row["id"]: row["data"] for row in projected["locations"]}
    lines.extend(move.describe() for move in await ended_moves(conn, npc_rows, location_rows))
    return "\n".join(lines)


def change_lines(
    changes: list[Change],
    impacts: dict[Target, Impact],
    cascades: dict[Target, dict[str, int]],
) -> list[str]:
    lines = []
    previous_table = None
    for change in changes:
        if change.table != previous_table:
            lines.append(f"{change.table}:")
            previous_table = change.table
        label = f"  {change.id}: {change.action}"
        if change.fields:
            label += f" [{', '.join(change.fields)}]"
        if change.action != "added":
            label += f" | {describe_impact(impacts.get(change.target))}"
        lines.append(label)
        if counts := cascades.get(change.target):
            breakdown = ", ".join(f"{table}: {count}" for table, count in sorted(counts.items()))
            lines.append(f"    Deleting would cascade to {sum(counts.values())} player rows ({breakdown}).")
    return lines


def describe_impact(impact: Impact | None) -> str:
    if impact is None:
        return "players (0)"
    players = ", ".join(sorted(impact.players))
    breakdown = ", ".join(f"{table}: {count}" for table, count in sorted(impact.counts.items()))
    return f"players ({len(impact.players)}) [{players}] | rows [{breakdown}]"


async def plan(release: ContentRelease) -> str:
    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        raise ValueError("DATABASE_URL must be set to plan content")
    try:
        target = database_target(database_url)
        checked_snapshot(release.catalogs)
    except (InvalidContent, RuntimeError) as error:
        raise ValueError(str(error)) from error
    conn = await asyncpg.connect(database_url)
    try:
        async with conn.transaction(isolation="repeatable_read", readonly=True):
            return f"Target database: {target}\n" + await collect(conn, release)
    finally:
        await conn.close()
