# proof-family: npc-workspaces
"""Exercise the PostgreSQL inventory projection through the three game surfaces."""

import asyncio
import json
from collections import deque
from collections.abc import AsyncIterator, Iterator

import asyncpg
import httpx
import pytest
from acceptance._server import mint_server_jwt, start_server
from acceptance.test_inventory_taint import InventoryHarness
from sample_fixtures import published_payloads

from db_inventory_snapshot import get_inventory_snapshot, get_player_inventory
from db_mutations import add_inventory_item
from inventory_refresh import publish_inventory
from world_schema import schema_row_errors, schema_validator


@pytest.fixture(scope="module")
def inventory_server(migrated_db: str) -> Iterator[tuple[str, deque[str]]]:
    logs: deque[str] = deque(maxlen=200)
    for server in start_server(migrated_db, log_tail=logs):
        yield server["base_url"], logs


@pytest.fixture
async def inventory_harness(reset_db_pool: str) -> AsyncIterator[InventoryHarness]:
    harness = InventoryHarness()
    try:
        yield await harness.start_inventory()
    finally:
        await harness.close()


async def test_inventory_snapshot_surfaces(inventory_harness, inventory_server) -> None:
    h = inventory_harness
    owner = h.players[0]
    faction = "fixture_tidemenders_circle"
    for item_id, quantity, tainted, stolen_from in [
        ("shortsword_basic", 5, True, None),
        ("shortsword_basic", 4, False, faction),
        ("oak_wood", 3, False, None),
        ("shortsword_basic", 2, False, None),
        ("crystal_flask", 1, False, None),
    ]:
        await add_inventory_item(owner, item_id, quantity, tainted=tainted, stolen_from=stolen_from)
    snapshot = json.loads(await h.pool.fetchval("SELECT inventory_snapshot($1)", owner))
    assert schema_row_errors(schema_validator("wire/inventory_snapshot.schema.json"), snapshot) == []
    items = snapshot["inventory"]
    assert snapshot["player_id"] == owner
    assert isinstance(snapshot["inventory_revision"], str)
    assert [(i["id"], i["type"], i["slot_info"]["quantity"], i["tainted"], i["stolen_from"]) for i in items] == [
        ("crystal_flask", "equipment", 1, False, None),
        ("oak_wood", "material", 3, False, None),
        ("shortsword_basic", "weapon", 2, False, None),
        ("shortsword_basic", "weapon", 4, False, faction),
        ("shortsword_basic", "weapon", 5, True, None),
    ]
    assert "image_url" not in items[0]
    assert [i["image_url"] for i in items[2:]] == ["/api/assets/images/item_shortsword"] * 3

    base_url, _ = inventory_server
    async with httpx.AsyncClient(base_url=base_url) as client:
        response = await client.get(
            "/api/inventory?player_id=another_owner",
            headers={"Authorization": f"Bearer {mint_server_jwt(owner)}"},
        )
    assert response.status_code == 200
    assert response.json() == snapshot
    assert await get_inventory_snapshot(owner) == snapshot
    await publish_inventory(h.sd, owner)
    assert published_payloads(h.sd.room) == [{"type": "inventory_updated", **snapshot}]

    voice = await h.command("query_info", {"kind": "inventory"})
    assert set(voice) == {"items", "target_id", "eligible_held_item_ids"}
    assert voice["target_id"] == owner
    for item, said in zip(items, voice["items"], strict=True):
        assert {key: said[key] for key in ("id", "name", "type", "tainted", "stolen_from")} == {
            key: item[key] for key in ("id", "name", "type", "tainted", "stolen_from")
        }
        assert said["quantity"] == item["slot_info"]["quantity"]
        assert said["item_target_id"] == f"item:{owner}:{item['id']}"
        assert {"image_url", "inventory_revision", "slot_info"}.isdisjoint(said)
    assert [i["transact_item_id"] for i in voice["items"]] == [
        "crystal_flask",
        "oak_wood",
        "shortsword_basic",
        f"clean:shortsword_basic:{faction}",
        "tainted:shortsword_basic",
    ]
    assert [i["quick_fingers_item"] for i in voice["items"]] == [
        "clean:crystal_flask",
        "clean:oak_wood",
        "clean:shortsword_basic",
        f"clean:shortsword_basic:{faction}",
        "tainted:shortsword_basic",
    ]
    assert voice["items"][3]["provenance"] == f"Stolen from {faction}"
    assert await get_player_inventory(owner) == items


@pytest.mark.parametrize("unknown_owner", [True, False], ids=["unknown-owner", "missing-catalog"])
async def test_inventory_snapshot_refusals(inventory_harness, inventory_server, unknown_owner, caplog) -> None:
    h = inventory_harness
    owner = h.players[0]
    await add_inventory_item(owner, "oak_wood", 1, tainted=False)
    if unknown_owner:
        # Keep the already connected actor while removing its durable owner.
        await h.pool.execute("DELETE FROM players WHERE player_id=$1", owner)
        diagnostic = f"Unknown inventory owner {owner}"
    else:
        await add_inventory_item(owner, "unknown_catalog_stack", 1, tainted=False)
        diagnostic = "Inventory id unknown_catalog_stack has no item or material catalog entry"

    with pytest.raises(asyncpg.InvalidParameterValueError, match=diagnostic):
        await get_player_inventory(owner)
    with pytest.raises(asyncpg.InvalidParameterValueError, match=diagnostic):
        await h.pool.fetchval("SELECT inventory_snapshot($1)", owner)
    with pytest.raises(asyncpg.InvalidParameterValueError, match=diagnostic):
        await get_inventory_snapshot(owner)
    with pytest.raises(asyncpg.InvalidParameterValueError, match=diagnostic):
        await publish_inventory(h.sd, owner)
    assert published_payloads(h.sd.room) == []

    error = await h.command("query_info", {"kind": "inventory"}, error=True)
    assert error == "An internal error occurred"
    assert diagnostic in caplog.text

    base_url, logs = inventory_server
    async with httpx.AsyncClient(base_url=base_url) as client:
        response = await client.get("/api/inventory", headers={"Authorization": f"Bearer {mint_server_jwt(owner)}"})
    assert response.status_code == 500
    assert response.json() == {"error": "Inventory refresh failed"}
    # The server's stdout drainer can receive the diagnostic after the HTTP response.
    for _ in range(100):
        if any(diagnostic in line for line in logs.copy()):
            break
        await asyncio.sleep(0.01)
    else:
        pytest.fail(f"Missing inventory diagnostic {diagnostic!r} in {list(logs.copy())!r}")
