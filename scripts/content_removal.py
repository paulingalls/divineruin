"""Admission and transactional deletion of omitted catalog rows."""

import asyncio
import json
from collections import defaultdict
from dataclasses import dataclass

import asyncpg
from content_holdings import (
    REFERENCES,
    CascadeRelations,
    Impact,
    Target,
    cascade_impacts,
    cascade_relations,
    player_impacts,
    reference_tables,
)
from seed_policy import (
    MUTABLE_SEED_TABLES,
    PK_COLUMN,
    TABLE_MAP,
    InvalidContent,
    catalog_rows,
)
from world_content_references import RETIRABLE_CATALOGS

from content_retirement import is_retired
from release_pin import live_dm_releases

# The rest of the seed also takes write or row locks on these live tables.
SEED_WRITE_TABLES = frozenset({"players", "player_quests", "merchant_state", "gathering_nodes", "npc_state"})
HELD_CATALOGS = frozenset(reference.catalog for reference in REFERENCES)


@dataclass(frozen=True)
class Removal:
    target: Target
    impact: Impact
    cascades: dict[str, int]
    reasons: list[str]

    @property
    def refusal(self) -> str | None:
        if not self.reasons:
            return None
        count = len(self.impact.players)
        noun = "player" if count == 1 else "players"
        return f"{self.target.table}.json: {self.target.id}: {'; '.join(self.reasons)} ({count} {noun})"


def compares_omissions(table: str, *, authored: bool) -> bool:
    return authored and table not in MUTABLE_SEED_TABLES


async def omitted_rows(conn: asyncpg.Connection, snapshot: dict) -> dict[Target, str]:
    absent = {}
    for filename, table in TABLE_MAP.items():
        if not compares_omissions(table, authored=filename in snapshot):
            continue
        key = PK_COLUMN.get(table, "id")
        ids = [identity for identity, _ in catalog_rows(snapshot, filename, table)]
        for row in await conn.fetch(
            f"SELECT {key}, data FROM public.{table} WHERE {key} <> ALL($1::text[])",
            ids,
        ):
            absent[Target(table, row[key])] = row["data"]
    return absent


async def lock_removals(conn: asyncpg.Connection, tables: set[str]) -> CascadeRelations:
    if not conn.is_in_transaction():
        raise InvalidContent("Content removal requires a seed transaction")
    relations = await cascade_relations(conn, tables)
    live = reference_tables(tables) | SEED_WRITE_TABLES | tables
    names = {f"public.{name}" for name in live} | {relation for children in relations.values() for relation in children}
    query = f"LOCK TABLE {', '.join(sorted(names))} IN EXCLUSIVE MODE NOWAIT"
    loop = asyncio.get_running_loop()
    deadline = loop.time() + 10
    waiting = False
    while True:
        try:
            # Roll back partial lock acquisition before waiting for any live writer.
            async with conn.transaction():
                await conn.execute(query)
            return relations
        except asyncpg.LockNotAvailableError as error:
            if loop.time() >= deadline:
                raise InvalidContent("Content removal timed out waiting for live play") from error
            if not waiting:
                print("Content removal is waiting for live play", flush=True)
                waiting = True
            await asyncio.sleep(0.05)


async def evaluate_removals(
    conn: asyncpg.Connection, absent: dict[Target, str], relations: CascadeRelations | None = None
) -> list[Removal]:
    if not absent:
        return []
    candidates = sorted(absent)
    impacts = await player_impacts(conn, candidates, holdings_only=True)
    if relations is None:
        relations = await cascade_relations(conn, {target.table for target in candidates})
    cascades = await cascade_impacts(conn, candidates, relations)
    grantable: dict[str, list[str]] = defaultdict(list)
    reasons: dict[Target, list[str]] = defaultdict(list)
    for target in candidates:
        if target.table in RETIRABLE_CATALOGS:
            if is_retired(json.loads(absent[target])):
                grantable[target.table].append(target.id)
            else:
                reasons[target].append("must be retired before removal")
        elif target.table in HELD_CATALOGS:
            grantable[target.table].append(target.id)

    # A session's snapshot can still hand out a row after the public row is gone.
    if grantable:
        for release in await live_dm_releases(conn):
            for table, ids in grantable.items():
                key = PK_COLUMN.get(table, "id")
                rows = await conn.fetch(
                    f"SELECT {key} AS id, data FROM {release['snapshot_schema']}.{table} WHERE {key} = ANY($1::text[])",
                    ids,
                )
                if table in RETIRABLE_CATALOGS:
                    retired = {row["id"] for row in rows if is_retired(json.loads(row["data"]))}
                    blocked, reason = set(ids) - retired, "older content release {} has a live DM session"
                else:
                    blocked, reason = {row["id"] for row in rows}, "content release {} has a live DM session"
                for identity in sorted(blocked):
                    reasons[Target(table, identity)].append(reason.format(release["id"]))

    removals = []
    for target in candidates:
        impact = impacts.get(target, Impact())
        cascade = cascades.get(target, Impact())
        impact.players.update(cascade.players)
        if cascade.counts:
            reasons[target].append("deletion would cascade to player rows")
        elif impact.players:
            reasons[target].append("still held")
        removals.append(Removal(target, impact, cascade.counts, reasons[target]))
    return removals


async def delete_removed(conn: asyncpg.Connection, removals: list[Removal], snapshot: dict) -> None:
    by_table: dict[str, list[str]] = defaultdict(list)
    for removal in removals:
        by_table[removal.target.table].append(removal.target.id)
    if npcs := by_table.get("npcs"):
        await conn.execute("DELETE FROM public.merchant_state WHERE npc_id = ANY($1::text[])", npcs)
        authored = {identity for identity, _ in catalog_rows(snapshot, "npc_state.json", "npc_state")}
        await conn.execute(
            "DELETE FROM public.npc_state WHERE npc_id = ANY($1::text[])",
            sorted(set(npcs) - authored),
        )
    if items := by_table.get("items"):
        await conn.execute(
            """
            UPDATE public.merchant_state
            SET data = (data - 'visit_id') #- ARRAY['current_inventory', data#>>'{feature_item,item_id}']
            WHERE data#>>'{feature_item,item_id}' = ANY($1::text[])
            """,
            items,
        )
    for table, ids in by_table.items():
        key = PK_COLUMN.get(table, "id")
        await conn.execute(f"DELETE FROM public.{table} WHERE {key} = ANY($1::text[])", ids)
