"""Crafting workspace access through registered tools and HTTP against real rentals."""

from __future__ import annotations

import asyncio
import json
import re
from collections import deque
from collections.abc import Iterator
from typing import Any

import asyncpg
import httpx
import pytest
from _zhael_fate_fixtures import game_tools
from acceptance._server import mint_server_jwt, start_server
from acceptance.seeds import seed_player
from livekit.agents import ToolError
from sample_fixtures import make_context

import db
from db_mutations import add_inventory_item, add_player_known_recipe
from dispatch_agent import DispatchAgent

pytestmark = pytest.mark.shipped_pack_pending

RECIPE = "iron_shield"
LOCATION = "millhaven"
BUNDLE_LOCATION = "accord_forge"
BUNDLE_NPC = "grimjaw_blacksmith"
EXPIRED = "NOW() - INTERVAL '1 hour'"
ACTIVE = "NOW() + INTERVAL '1 day'"
INVALID_WORKSPACE = "Invalid workspace_rentals.workspace_type: kitchen"
SERVER_LOG: deque[str] = deque(maxlen=200)


@pytest.fixture(scope="module")
def capstone_server(migrated_db: str) -> Iterator[dict[str, str]]:
    yield from start_server(migrated_db, log_tail=SERVER_LOG)


async def _seed_forge_crafter(player_id: str, location_id: str = LOCATION) -> None:
    pool = await db.get_pool()
    await seed_player(pool, player_id=player_id, location_id=location_id)
    await pool.execute(
        """UPDATE players SET data = jsonb_set(data, '{proficiencies}', '["crafting"]'::jsonb)
           WHERE player_id = $1""",
        player_id,
    )
    await add_player_known_recipe(player_id, RECIPE, "field_craft", conn=pool)
    recipe = json.loads(await pool.fetchval("SELECT data FROM recipes WHERE id = $1", RECIPE))
    for material in recipe["materials"]:
        await add_inventory_item(player_id, material["material_id"], material["quantity"], tainted=False, conn=pool)


async def _set_rental(
    player_id: str, expires_sql: str, *, location_id: str = LOCATION, workspace_type: str = "forge"
) -> None:
    pool = await db.get_pool()
    await pool.execute(
        f"""
        INSERT INTO workspace_rentals (id, player_id, location_id, workspace_type, source, expires_at)
        VALUES ($1, $2, $3, $4, 'rental', {expires_sql})
        """,
        f"wr_{player_id}_{workspace_type}",
        player_id,
        location_id,
        workspace_type,
    )


async def _voice(player_id: str, location_id: str, verb: str, **arguments: Any) -> dict[str, Any]:
    session = make_context(player_id=player_id, location_id=location_id).userdata
    call = game_tools(session, agent=DispatchAgent())
    with session._bind_authenticated_actor(player_id, 1, lambda *_: None):
        return await call(verb, **arguments)


async def _start_voice(player_id: str) -> dict[str, Any]:
    return await _voice(player_id, LOCATION, "begin_activity", activity={"kind": "crafting", "recipe_id": RECIPE})


async def _post_craft(server: dict[str, str], player_id: str) -> httpx.Response:
    async with httpx.AsyncClient(base_url=server["base_url"], timeout=10.0) as client:
        return await client.post(
            "/api/activities",
            headers={"Authorization": f"Bearer {mint_server_jwt(player_id=player_id)}"},
            json={"type": "crafting", "parameters": {"recipe_id": RECIPE}},
        )


async def _inventory(player_id: str) -> list[asyncpg.Record]:
    return await (await db.get_pool()).fetch(
        "SELECT * FROM player_inventory WHERE player_id = $1 ORDER BY item_id, tainted, stolen_from", player_id
    )


async def _assert_no_craft(player_id: str, inventory: list[asyncpg.Record]) -> None:
    pool = await db.get_pool()
    assert await pool.fetchval("SELECT COUNT(*) FROM async_activities WHERE player_id = $1", player_id) == 0
    assert await _inventory(player_id) == inventory


async def _assert_forge_snapshot(player_id: str, activity_id: str, access: list[str]) -> None:
    pool = await db.get_pool()
    raw = await pool.fetchval(
        "SELECT data->'parameters' FROM async_activities WHERE id = $1 AND player_id = $2", activity_id, player_id
    )
    assert raw is not None
    params = json.loads(raw)
    assert params["workspace_required"] == "forge"
    assert params["workspace_access"] == access


@pytest.mark.parametrize(
    ("expires_sql", "access"), [(EXPIRED, ["field"]), (ACTIVE, ["field", "forge"])], ids=["expired", "active"]
)
async def test_timed_forge_rental_reaches_query_and_both_starts(
    capstone_server: dict[str, str], reset_db_pool: str, expires_sql: str, access: list[str]
) -> None:
    http_player, voice_player = "player_m52_timed_http", "player_m52_timed_voice"
    pool = await db.get_pool()
    try:
        for player_id in (http_player, voice_player):
            await _seed_forge_crafter(player_id)
            await _set_rental(player_id, expires_sql)
        assert (await _voice(voice_player, LOCATION, "query_info", kind="workspaces"))["accessible"] == access

        if expires_sql == EXPIRED:
            before = await _inventory(voice_player)
            with pytest.raises(ToolError, match="Cannot craft Iron Shield: no access to a forge workspace"):
                await _start_voice(voice_player)
            await _assert_no_craft(voice_player, before)

            before = await _inventory(http_player)
            response = await _post_craft(capstone_server, http_player)
            assert response.status_code == 400, response.text
            assert response.json()["error"] == "no access to a forge workspace"
            await _assert_no_craft(http_player, before)
        else:
            receipt = await _start_voice(voice_player)
            await _assert_forge_snapshot(voice_player, receipt["activity_id"], access)
            response = await _post_craft(capstone_server, http_player)
            assert response.status_code == 200, response.text
            await _assert_forge_snapshot(http_player, response.json()["activity_id"], access)
    finally:
        await pool.execute("DELETE FROM players WHERE player_id = ANY($1::text[])", [http_player, voice_player])


@pytest.mark.parametrize(
    ("expires_sql", "local", "own", "workspace_type", "access"),
    [
        pytest.param("NULL", True, True, "forge", ["field", "forge"], id="standing"),
        pytest.param(ACTIVE, False, True, "forge", ["field"], id="wrong-location"),
        pytest.param(ACTIVE, True, False, "forge", ["field"], id="wrong-player"),
        pytest.param(EXPIRED, True, True, "kitchen", ["field"], id="malformed-expired"),
        pytest.param(ACTIVE, False, True, "kitchen", ["field"], id="malformed-wrong-location"),
        pytest.param(ACTIVE, True, False, "kitchen", ["field"], id="malformed-wrong-player"),
    ],
)
async def test_workspace_query_validates_only_selected_rentals(
    reset_db_pool: str, expires_sql: str, local: bool, own: bool, workspace_type: str, access: list[str]
) -> None:
    player_id, other_player = "player_m52_lookup", "player_m52_other"
    pool = await db.get_pool()
    try:
        await seed_player(pool, player_id=player_id, location_id=LOCATION)
        if not own:
            await seed_player(pool, player_id=other_player, location_id=LOCATION)
        await _set_rental(
            player_id if own else other_player,
            expires_sql,
            location_id=LOCATION if local else BUNDLE_LOCATION,
            workspace_type=workspace_type,
        )
        receipt = await _voice(player_id, LOCATION, "query_info", kind="workspaces")
        assert receipt["accessible"] == access
    finally:
        await pool.execute("DELETE FROM players WHERE player_id = ANY($1::text[])", [player_id, other_player])


@pytest.mark.parametrize("surface", ["lookup", "voice", "http"])
async def test_malformed_selected_rental_fails_loudly(
    capstone_server: dict[str, str], reset_db_pool: str, surface: str
) -> None:
    player_id = f"player_m52_bad_{surface}"
    pool = await db.get_pool()
    try:
        await _seed_forge_crafter(player_id)
        await _set_rental(player_id, ACTIVE)
        await _set_rental(player_id, ACTIVE, workspace_type="kitchen")
        before = await _inventory(player_id)
        if surface == "lookup":
            with pytest.raises(asyncpg.PostgresError, match=f"^{re.escape(INVALID_WORKSPACE)}$"):
                await _voice(player_id, LOCATION, "query_info", kind="workspaces")
        elif surface == "voice":
            with pytest.raises(asyncpg.PostgresError, match=f"^{re.escape(INVALID_WORKSPACE)}$"):
                await _start_voice(player_id)
        else:
            SERVER_LOG.clear()
            response = await _post_craft(capstone_server, player_id)
            assert response.status_code == 500, response.text
            assert response.json() == {"error": "Internal server error"}
            diagnostic = f"[activities] create failed: PostgresError: {INVALID_WORKSPACE}"
            deadline = asyncio.get_running_loop().time() + 2
            while diagnostic not in SERVER_LOG and asyncio.get_running_loop().time() < deadline:
                await asyncio.sleep(0.02)
            assert diagnostic in SERVER_LOG, SERVER_LOG.copy()
        await _assert_no_craft(player_id, before)
    finally:
        await pool.execute("DELETE FROM players WHERE player_id = $1", player_id)


async def test_python_bundle_rental_is_read_by_the_ts_gate_as_forge_access(
    capstone_server: dict[str, str], reset_db_pool: str
) -> None:
    player_id = "player_m52_bundle"
    pool = await db.get_pool()
    try:
        await _seed_forge_crafter(player_id, BUNDLE_LOCATION)
        await pool.execute(
            "UPDATE players SET data = data || jsonb_build_object('gold', 5.0) WHERE player_id = $1", player_id
        )
        await add_inventory_item(player_id, "artificers_portable_lab", 1, tainted=False, conn=pool)
        await (await db.get_redis()).delete(f"location:{BUNDLE_LOCATION}")
        rental = await _voice(
            player_id,
            BUNDLE_LOCATION,
            "begin_activity",
            activity={"kind": "workspace", "workspace_type": "forge_laboratory", "npc_id": BUNDLE_NPC, "days": 1},
        )
        assert rental["price_sp"] == 12.0, rental
        rows = await pool.fetch(
            "SELECT workspace_type FROM workspace_rentals WHERE player_id = $1 ORDER BY workspace_type", player_id
        )
        assert [row["workspace_type"] for row in rows] == ["forge", "laboratory"]

        access = ["field", "forge", "laboratory", "workshop"]
        assert (await _voice(player_id, BUNDLE_LOCATION, "query_info", kind="workspaces"))["accessible"] == access
        response = await _post_craft(capstone_server, player_id)
        assert response.status_code == 200, response.text
        await _assert_forge_snapshot(player_id, response.json()["activity_id"], access)
    finally:
        await pool.execute("DELETE FROM players WHERE player_id = $1", player_id)
