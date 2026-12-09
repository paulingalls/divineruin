"""Shared fixtures for craft collection through voice and REST."""

import json
from collections.abc import AsyncIterator, Iterator
from types import SimpleNamespace
from uuid import uuid4

import asyncpg
import httpx
import pytest
from _unbound_path_fixtures import world as world
from _zhael_fate_fixtures import game_tools
from acceptance._server import mint_server_jwt, start_server
from acceptance.test_common_bond_crafting import stock
from sample_fixtures import published_payloads
from test_patron_engine_aelora_craft import create, poll

import db
import db_activity_queries
from dispatch_agent import DispatchAgent
from purification_tools import purification_outcome

CLUB = "club_wooden"
KEEP = {"id": "keep", "label": "Keep the item"}
SELL = {"id": "sell", "label": "Set it aside to sell"}


@pytest.fixture
async def dev_db_pool(reset_db_pool: str) -> asyncpg.Pool:
    return await db.get_pool()


@pytest.fixture(scope="module")
def crafting_server(migrated_db: str) -> Iterator[dict[str, str]]:
    yield from start_server(migrated_db)


@pytest.fixture
async def bench(world: SimpleNamespace) -> AsyncIterator[SimpleNamespace]:
    world.item_ids = []
    world.agent = DispatchAgent()
    world.call = game_tools(world.ctx.userdata, agent=world.agent)
    try:
        yield world
    finally:
        await world.pool.execute("DELETE FROM async_activities WHERE player_id = ANY($1)", world.ids)
        await world.pool.execute("DELETE FROM player_inventory WHERE player_id = ANY($1)", world.ids)
        await world.pool.execute("DELETE FROM items WHERE id = ANY($1)", world.item_ids)


async def craft(
    bench: SimpleNamespace,
    *,
    owner: int = 0,
    item: str | None = CLUB,
    status: str = "resolved",
    kind: str = "crafting",
    options: tuple[dict, ...] = (KEEP, SELL),
) -> str:
    activity = f"craft_{uuid4().hex}"
    data = {
        "status": status,
        "activity_type": kind,
        "decision_options": options,
        "outcome": {
            "crafted_item_id": item,
            "crafted_item_name": "Wooden Club" if item else None,
            "tier": "success" if item else "failure",
        },
        "narration_text": "The last knock settles it.",
    }
    if kind == "purification":
        outcome = purification_outcome({"parameters": {"item_id": CLUB, "quantity": 1}})
        data.update(outcome=outcome, decision_options=outcome["decision_options"])
    await bench.pool.execute(
        "INSERT INTO async_activities (id, player_id, data) VALUES ($1,$2,$3)",
        activity,
        bench.ids[owner],
        json.dumps(data),
    )
    return activity


async def resolve_club(bench: SimpleNamespace) -> str:
    await stock(bench, known=True)
    queued = await create(bench, "wooden_club")
    outcome, _, _ = await poll(bench, queued, 15)
    assert (outcome["tier"], outcome["crafted_item_id"], outcome["decision_options"]) == (
        "success",
        CLUB,
        [KEEP, SELL],
    )
    return queued["id"]


async def state(bench: SimpleNamespace, activity: str) -> tuple:
    async with bench.pool.acquire() as conn:
        row = await conn.fetchrow("SELECT * FROM async_activities WHERE id=$1", activity)
        players = await conn.fetch("SELECT * FROM players WHERE player_id=ANY($1) ORDER BY player_id", bench.ids)
        stacks = await conn.fetch(
            "SELECT * FROM player_inventory WHERE player_id=ANY($1) ORDER BY player_id,item_id,tainted", bench.ids
        )
    return row, players, stacks


async def voice(bench: SimpleNamespace, activity: str, decision: str | None = None) -> dict:
    args = {} if decision is None else {"decision": decision}
    return await bench.call("resolve_activity", kind="crafting", id=activity, **args)


async def http(server: dict, player: str, activity: str, decision: str) -> httpx.Response:
    async with httpx.AsyncClient() as client:
        return await client.post(
            f"{server['base_url']}/api/activities/{activity}/decide",
            headers={"Authorization": f"Bearer {mint_server_jwt(player)}"},
            json={"decision_id": decision},
        )


async def insert_item(bench: SimpleNamespace, properties: dict) -> str:
    item = f"crafted_test_{uuid4().hex}"
    template = await bench.pool.fetchval("SELECT data FROM items WHERE id=$1", CLUB)
    data = {**json.loads(template), **properties, "id": item}
    await bench.pool.execute("INSERT INTO items (id,data) VALUES ($1,$2)", item, json.dumps(data))
    bench.item_ids.append(item)
    return item


async def saved(bench: SimpleNamespace, activity: str) -> dict:
    row = await db_activity_queries.get_activity(activity, conn=bench.pool)
    assert row is not None
    return row


async def gold(bench: SimpleNamespace, player: str) -> float:
    return await bench.pool.fetchval(
        "SELECT COALESCE((data->>'gold')::float8,0) FROM players WHERE player_id=$1", player
    )


def packets(bench: SimpleNamespace) -> list[dict]:
    return published_payloads(bench.ctx.userdata.room)
