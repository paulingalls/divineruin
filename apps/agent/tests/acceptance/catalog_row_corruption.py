"""Temporarily corrupt and restore a row in a seeded test catalog."""

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import cast

import asyncpg

from aethos_clock import load_world_clock
from creation_subset import load_creation_offer

MISSING = object()


@asynccontextmanager
async def corrupt_row(
    url: str,
    table: str,
    row_id: str,
    pointer: str,
    patch: object,
) -> AsyncIterator[asyncpg.Connection]:
    pk = {"god_agent_state": "god_id", "voice_registry": "character_id"}.get(table, "id")
    connection = await asyncpg.connect(url)
    try:
        original = await connection.fetchval(f"SELECT data FROM {table} WHERE {pk} = $1", row_id)
        assert original is not None
        if pointer == "/":
            try:
                await connection.execute(f"DELETE FROM {table} WHERE {pk} = $1", row_id)
                yield connection
            finally:
                await connection.execute(f"INSERT INTO {table} ({pk}, data) VALUES ($1, $2)", row_id, original)
            return
        corrupt = json.loads(original)
        if table == "racial_resonance_bonuses" and pointer == "/id":
            corrupt["modifiers"] = {"primal_reduction": 1}
        target = corrupt
        *parents, field = pointer[1:].split("/")
        for part in parents:
            target = target[int(part) if isinstance(target, list) else part]
        if patch is MISSING:
            cast(dict, target).pop(field, None)
        elif isinstance(target, list):
            target[int(field)] = patch
        else:
            target[field] = patch
        try:
            await connection.execute(f"UPDATE {table} SET data = $2 WHERE {pk} = $1", row_id, json.dumps(corrupt))
            yield connection
        finally:
            await connection.execute(f"UPDATE {table} SET data = $2 WHERE {pk} = $1", row_id, original)
            if table == "world_clock":
                await load_world_clock()
            if table == "creation_offer":
                await load_creation_offer()
    finally:
        await connection.close()
