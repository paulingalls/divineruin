"""Shared fixtures for craft collection through voice and REST."""

import json
import random
from collections.abc import AsyncIterator, Iterator
from types import SimpleNamespace
from uuid import uuid4

import asyncpg
import httpx
import pytest
from _unbound_path_fixtures import world as world
from _zhael_fate_fixtures import game_tools
from acceptance._server import mint_server_jwt, start_server
from acceptance.test_artificer_slot_e2e import CRAFT, _begin, _voice
from acceptance.test_common_bond_crafting import stock
from dice_seeds import seed_for_d20
from sample_fixtures import published_payloads
from test_patron_engine_aelora_craft import create, poll

import db
import db_activity_queries
import db_mutations
import db_queries
from async_worker_claim import claim_resolving
from crafting_resolution import resolve_crafting_outcome
from dispatch_agent import DispatchAgent
from purification_tools import purification_outcome

CLUB = "club_wooden"
LOCATION = "fixture_quay"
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
    world.ctx.userdata.location_id = LOCATION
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
    player = bench.ids[owner]
    if kind == "purification":
        original = await bench.pool.fetchval("SELECT data FROM players WHERE player_id=$1", player)
        await bench.pool.execute(
            "UPDATE players SET data=jsonb_set(data, '{class}', '\"artificer\"') WHERE player_id=$1", player
        )
        try:
            await db_mutations.add_inventory_item(player, "rend_shard", 1, tainted=True, conn=bench.pool)
            args = {"item_id": "rend_shard", "quantity": 1}
            activity = (await _begin(player, kind, args, location_id=LOCATION))["activity_id"]
        finally:
            await bench.pool.execute("UPDATE players SET data=$2 WHERE player_id=$1", player, original)
        outcome = purification_outcome(await saved(bench, activity))
        await db_mutations.update_activity(
            activity, {"status": "resolved", "outcome": outcome, "decision_options": outcome["decision_options"]}
        )
        return activity

    await stock(bench, known=True, player_id=player)
    activity = (await _begin(player, "crafting", CRAFT, location_id=LOCATION))["activity_id"]
    if status == "resolving":
        async with db.transaction() as conn:
            assert await claim_resolving(activity, conn)
    if status in {"in_progress", "resolving"}:
        return activity

    launch = await saved(bench, activity)
    player_data = await db_queries.get_player(player)
    assert player_data is not None
    outcome = await resolve_crafting_outcome(launch, player_data, rng=random.Random(seed_for_d20(12 if item else 1)))
    outcome.update(crafted_item_id=item, decision_options=list(options))
    await db_mutations.update_activity(
        activity,
        {
            "status": "resolved",
            "outcome": outcome,
            "decision_options": list(options),
            "narration_text": "The last knock settles it.",
        },
    )
    if status == "collected":
        await _voice(player, LOCATION)("resolve_activity", kind="crafting", id=activity, decision="keep")
    return activity


async def resolve_club(bench: SimpleNamespace, *, options: list[dict] | None = None) -> str:
    await stock(bench, known=True)
    queued = await create(bench, "wooden_club")
    outcome, _, _ = await poll(bench, queued, seed_for_d20(8), capture_prompt=False)
    assert (outcome["tier"], outcome["crafted_item_id"], outcome["decision_options"]) == (
        "success",
        CLUB,
        [KEEP, SELL] if options is None else options,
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
