# proof-family: inventory-crafting
"""Craft start refuses an unstamped pledge before charging inventory."""

from types import SimpleNamespace

import asyncpg
import pytest
from _unbound_path_fixtures import world as world
from acceptance.craft_blessing_walk import BASE_BOUNDS, ODD_RECIPE, SERVER_LOG, post_craft
from acceptance.craft_blessing_walk import blessing_recipe_cache as blessing_recipe_cache
from acceptance.craft_blessing_walk import crafting_server as crafting_server
from test_patron_engine_kindra_craft import assert_creation, create, prepare

import db
import db_activity_queries
import db_queries
from db_mutations_divine import update_divine_favor

# Exercises the authored Kindra Craft Blessing tier gates.
pytestmark = pytest.mark.pack_acceptance


@pytest.fixture
async def dev_db_pool(reset_db_pool: str) -> asyncpg.Pool:
    return await db.get_pool()


@pytest.mark.parametrize(
    ("via", "patron", "corruption"),
    [
        ("voice", "kindra", "data #- '{divine_favor,tier}'"),
        ("rest", "kindra", "jsonb_set(data, '{divine_favor,tier}', 'null')"),
        ("rest", "veythar", "data #- '{divine_favor,tier}'"),
    ],
)
async def test_bound_player_with_no_tier_cannot_start(
    world: SimpleNamespace,
    crafting_server: dict[str, str],
    blessing_recipe_cache: None,
    via: str,
    patron: str,
    corruption: str,
) -> None:
    await prepare(world, ODD_RECIPE, patron, 25, 61)
    player_id = world.ids[0]
    assert (
        await world.pool.fetchval("SELECT data #>> '{divine_favor,tier}' FROM players WHERE player_id = $1", player_id)
        == "Devoted"
    )
    before = await db_queries.get_inventory_snapshot(player_id)
    await world.pool.execute(f"UPDATE players SET data = {corruption} WHERE player_id = $1", player_id)
    if via == "voice":
        with pytest.raises(asyncpg.PostgresError, match=r"Missing divine_favor\.tier"):
            await create(world, ODD_RECIPE)
    else:
        response = await post_craft(crafting_server, player_id, ODD_RECIPE)
        assert response.status_code == 500, response.text
        assert f"Missing divine_favor.tier for player {player_id}" in "\n".join(SERVER_LOG)
    assert not await world.pool.fetchval("SELECT 1 FROM async_activities WHERE player_id = $1", player_id)
    assert await db_queries.get_inventory_snapshot(player_id) == before

    await update_divine_favor(player_id, 25, conn=world.pool)
    if via == "voice":
        row = await create(world, ODD_RECIPE)
        assert row["parameters"]["craft_blessing"]["tier"] == "Devoted"
    else:
        response = await post_craft(crafting_server, player_id, ODD_RECIPE)
        assert response.status_code == 200, response.text


@pytest.mark.parametrize(
    ("via", "patron", "legacy"),
    [
        ("voice", "none", "data #- '{divine_favor,patron}'"),
        ("rest", "none", "jsonb_set(data, '{divine_favor,patron}', 'null')"),
        ("voice", "none", None),
        ("rest", "none", "data - 'divine_favor'"),
        ("rest", "veythar", None),
    ],
)
async def test_craft_without_kindra_keeps_recipe_bounds(
    world: SimpleNamespace,
    crafting_server: dict[str, str],
    blessing_recipe_cache: None,
    via: str,
    patron: str,
    legacy: str | None,
) -> None:
    await prepare(world, ODD_RECIPE, patron, 25, 61)
    player_id = world.ids[0]
    if legacy:
        await world.pool.execute(f"UPDATE players SET data = {legacy} WHERE player_id = $1", player_id)
    if via == "voice":
        row = await create(world, ODD_RECIPE)
    else:
        response = await post_craft(crafting_server, player_id, ODD_RECIPE)
        assert response.status_code == 200, response.text
        row = await db_activity_queries.get_activity(response.json()["activity_id"])
        assert row is not None
    assert_creation(row, BASE_BOUNDS, None)
