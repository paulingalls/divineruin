"""The REST producer allows sub-Expert tainted work; completion remains the tainted-material gate.
Rent a laboratory so workspace refusal cannot hide that gate. Call resolution directly to avoid LLM narration."""

from __future__ import annotations

import asyncio
import json
import random
from collections.abc import Iterator
from datetime import datetime
from uuid import uuid4

import asyncpg
import httpx
import pytest
from _zhael_fate_fixtures import game_tools
from acceptance._server import mint_server_jwt, start_server
from acceptance.seeds import seed_player
from livekit.agents import ToolError
from sample_fixtures import make_context

import db
import recipes
from async_rules import resolve_crafting
from db_mutations import add_inventory_item, add_player_known_recipe
from dispatch_agent import DispatchAgent

pytestmark = pytest.mark.shipped_pack_pending

# A seeded TAINTED laboratory recipe. The player rents a laboratory so the story-006
# workspace gate passes; being sub-Expert, the resolution tainted-Expert gate must fail.
TAINTED_LAB_RECIPE = "ward_stone"
CUSTOM_RECIPE = "wooden_club"


@pytest.fixture(scope="module")
def gate_server(migrated_db: str) -> Iterator[dict[str, str]]:
    async def prepare() -> str:
        conn = await asyncpg.connect(migrated_db)
        try:
            original = await conn.fetchval("SELECT data FROM recipes WHERE id = $1", CUSTOM_RECIPE)
            data = json.loads(original)
            data["duration_min_seconds"], data["duration_max_seconds"] = 7200, 18000
            await conn.execute("UPDATE recipes SET data = $2 WHERE id = $1", CUSTOM_RECIPE, json.dumps(data))
            return original
        finally:
            await conn.close()

    async def restore(original: str) -> None:
        conn = await asyncpg.connect(migrated_db)
        try:
            await conn.execute("UPDATE recipes SET data = $2 WHERE id = $1", CUSTOM_RECIPE, original)
        finally:
            await conn.close()

    original = asyncio.run(prepare())
    try:
        yield from start_server(migrated_db)
    finally:
        asyncio.run(restore(original))


@pytest.fixture(autouse=True)
def content_cache_namespace(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CONTENT_CACHE_PREFIX", f"crafting_duration:{uuid4().hex}:")


@pytest.mark.parametrize(
    ("recipe_id", "bounds", "template_duration"),
    [("healing_poultice", (900, 1800), "0-1h"), (CUSTOM_RECIPE, (7200, 18000), "2-5h")],
)
async def test_recipe_duration_reaches_both_surfaces(
    gate_server: dict[str, str],
    reset_db_pool: str,
    recipe_id: str,
    bounds: tuple[int, int],
    template_duration: str,
) -> None:
    pool = await db.get_pool()
    http_player, voice_player = "player_duration_http", "player_duration_voice"
    player_ids = [http_player, voice_player]
    raw = await pool.fetchval("SELECT data FROM recipes WHERE id = $1", recipe_id)
    materials = json.loads(raw)["materials"]
    location_id = "accord_guild_hall"
    try:
        for player_id in player_ids:
            await seed_player(pool, player_id=player_id, location_id=location_id)
            favor = await pool.fetchval("SELECT data->>'divine_favor' FROM players WHERE player_id = $1", player_id)
            assert favor is None
            await add_player_known_recipe(player_id, recipe_id, "field_craft", conn=pool)
            for material in materials:
                await add_inventory_item(
                    player_id, material["material_id"], material["quantity"], tainted=False, conn=pool
                )

        headers = {"Authorization": f"Bearer {mint_server_jwt(player_id=http_player)}"}
        async with httpx.AsyncClient(base_url=gate_server["base_url"], headers=headers, timeout=10) as client:
            response = await client.post(
                "/api/activities", json={"type": "crafting", "parameters": {"recipe_id": recipe_id}}
            )
            templates = await client.get("/api/activity-templates")

        assert response.status_code == 200, response.text
        session = make_context(voice_player, location_id=location_id).userdata
        call = game_tools(session, agent=DispatchAgent())
        with session._bind_authenticated_actor(voice_player, 1, lambda *_: None):
            if recipe_id == "healing_poultice":
                assert (await call("query_info", kind="workspaces"))["accessible"] == ["field"]
            voice_receipt = await call("begin_activity", activity={"kind": "crafting", "recipe_id": recipe_id})

        for player_id, receipt in zip(player_ids, [response.json(), voice_receipt], strict=True):
            raw = await pool.fetchval(
                "SELECT data FROM async_activities WHERE id = $1 AND player_id = $2", receipt["activity_id"], player_id
            )
            assert raw is not None, (player_id, receipt)
            data = json.loads(raw)
            assert (data["duration_min_seconds"], data["duration_max_seconds"]) == bounds, player_id
            assert data["parameters"]["workspace_access"] == ["field"]
            assert "craft_blessing" not in data["parameters"]
            start = datetime.fromisoformat(data["start_time"])
            resolve_at = datetime.fromisoformat(data["resolve_at"])
            assert bounds[0] <= (resolve_at - start).total_seconds() <= bounds[1]
            assert datetime.fromisoformat(receipt["resolve_at_estimate"]) == resolve_at

        assert templates.status_code == 200, templates.text
        crafting = next(group for group in templates.json()["groups"] if group["type"] == "crafting")
        template = next(item for item in crafting["items"] if item["id"] == recipe_id)
        assert template["duration"] == template_duration
    finally:
        await pool.execute("DELETE FROM players WHERE player_id = ANY($1::text[])", player_ids)


@pytest.mark.parametrize("surface", ["http", "voice"])
async def test_portable_lab_allows_laboratory_but_not_forge(
    gate_server: dict[str, str], reset_db_pool: str, surface: str
) -> None:
    pool = await db.get_pool()
    player_id = f"player_lab_access_{surface}"
    location_id = "accord_guild_hall"
    laboratory_recipe, forge_recipe = "healing_potion", "iron_shield"
    inventory_query = "SELECT * FROM player_inventory WHERE player_id = $1 ORDER BY item_id, tainted, stolen_from"
    await seed_player(pool, player_id=player_id, class_="artificer", location_id=location_id)
    try:
        await pool.execute(
            """UPDATE players SET data = jsonb_set(data, '{proficiencies}', '["crafting"]'::jsonb)
               WHERE player_id = $1""",
            player_id,
        )
        for recipe_id in (laboratory_recipe, forge_recipe):
            recipe = await recipes.get_recipe(recipe_id)
            assert recipe is not None
            await add_player_known_recipe(player_id, recipe_id, "field_craft", conn=pool)
            for material in recipe["materials"]:
                await add_inventory_item(
                    player_id, material["material_id"], material["quantity"], tainted=False, conn=pool
                )
        await add_inventory_item(player_id, "artificers_portable_lab", 1, tainted=False, conn=pool)
        access = ["field", "laboratory", "workshop"]
        if surface == "voice":
            session = make_context(player_id, location_id=location_id).userdata
            call = game_tools(session, agent=DispatchAgent())
            with session._bind_authenticated_actor(player_id, 1, lambda *_: None):
                receipt = await call("begin_activity", activity={"kind": "crafting", "recipe_id": laboratory_recipe})
                before = await pool.fetch(inventory_query, player_id)
                with pytest.raises(ToolError, match="Cannot craft Iron Shield: no access to a forge workspace"):
                    await call("begin_activity", activity={"kind": "crafting", "recipe_id": forge_recipe})
                assert (await call("query_info", kind="workspaces"))["accessible"] == access
        else:
            headers = {"Authorization": f"Bearer {mint_server_jwt(player_id=player_id)}"}
            async with httpx.AsyncClient(base_url=gate_server["base_url"], headers=headers, timeout=10) as client:
                response = await client.post(
                    "/api/activities", json={"type": "crafting", "parameters": {"recipe_id": laboratory_recipe}}
                )
                assert response.status_code == 200, response.text
                receipt = response.json()
                before = await pool.fetch(inventory_query, player_id)
                response = await client.post(
                    "/api/activities", json={"type": "crafting", "parameters": {"recipe_id": forge_recipe}}
                )
            assert response.status_code == 400, response.text
            assert response.json()["error"] == "no access to a forge workspace"

        assert await pool.fetch(inventory_query, player_id) == before
        rows = await pool.fetch("SELECT id, data FROM async_activities WHERE player_id = $1", player_id)
        assert [row["id"] for row in rows] == [receipt["activity_id"]]
        data = json.loads(rows[0]["data"])
        assert data["slot"] == "crafting"
        assert data["parameters"]["workspace_required"] == "laboratory"
        assert data["parameters"]["workspace_access"] == access
    finally:
        await pool.execute("DELETE FROM players WHERE player_id = $1", player_id)


async def test_rest_created_tainted_craft_fails_the_expert_gate_at_resolution(
    gate_server: dict[str, str], reset_db_pool: str
) -> None:
    player_id = "player_gate_e2e"
    pool = await db.get_pool()
    # Default class; no skill_advancement row -> crafting tier captured as "untrained".
    await seed_player(pool, player_id=player_id, location_id="accord_guild_hall")
    await pool.execute("DELETE FROM async_activities WHERE player_id = $1", player_id)
    await pool.execute("DELETE FROM workspace_rentals WHERE player_id = $1", player_id)

    recipe = await recipes.get_recipe(TAINTED_LAB_RECIPE)
    assert recipe is not None
    assert recipe["workspace_required"] == "laboratory"
    assert recipe["tainted_materials"] is True

    # Rent a laboratory at the player's location so the story-006 workspace gate passes —
    # isolating the tainted-Expert gate as the thing resolution must catch.
    await pool.execute(
        """
        INSERT INTO workspace_rentals (id, player_id, location_id, workspace_type, source, expires_at)
        VALUES ($1, $2, 'accord_guild_hall', 'laboratory', 'rental', NULL)
        ON CONFLICT (id) DO NOTHING
        """,
        f"rental_{player_id}",
        player_id,
    )
    # Stock materials so the REST create reaches 200 (it checks materials + workspace + slot,
    # NOT recipe tier / tainted — those are the bypass this test exercises).
    for mat in recipe["materials"]:
        await pool.execute(
            """
            INSERT INTO player_inventory (player_id, item_id, data) VALUES ($1, $2, $3::jsonb)
            ON CONFLICT (player_id, item_id, tainted, stolen_from) DO UPDATE SET data = $3::jsonb
            """,
            player_id,
            mat["material_id"],
            json.dumps({"quantity": mat["quantity"] + 5}),
        )

    resp = httpx.post(
        f"{gate_server['base_url']}/api/activities",
        headers={"Authorization": f"Bearer {mint_server_jwt(player_id=player_id)}"},
        json={"type": "crafting", "parameters": {"recipe_id": TAINTED_LAB_RECIPE}},
        timeout=10.0,
    )
    # Workspace gate passes (lab rented); no tainted gate at the REST layer -> created.
    assert resp.status_code == 200, resp.text
    activity_id = resp.json()["activity_id"]

    row = await pool.fetchrow("SELECT data FROM async_activities WHERE id = $1", activity_id)
    assert row is not None
    params = json.loads(row["data"])["parameters"]
    assert "laboratory" in params["workspace_access"]  # rental granted lab access
    assert params["crafting_tier"] == "untrained"  # sub-Expert
    assert params["tainted_materials"] is True

    # Resolution re-checks the captured tier against the tainted gate and FAILS the craft.
    # player_data is unused on the gate-fail path (it short-circuits before the roll).
    outcome = resolve_crafting(
        {},
        params,
        workspace_access=params["workspace_access"],
        crafting_tier=params["crafting_tier"],
        rng=random.Random(0),
    )
    assert outcome.tier == "failure"
    assert outcome.crafted_item_id is None
    assert outcome.narrative_context["gate"] == "tainted_expert"
    assert outcome.materials_returned == []

    await pool.execute("DELETE FROM async_activities WHERE player_id = $1", player_id)
    await pool.execute("DELETE FROM workspace_rentals WHERE player_id = $1", player_id)
