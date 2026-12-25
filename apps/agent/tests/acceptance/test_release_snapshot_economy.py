# proof-family: sessions
"""Shared gathering and merchant state across independently pinned DM sessions."""

import json
from pathlib import Path

import asyncpg
from acceptance._seed_snapshot import default_mode as default_mode
from acceptance.release_session_peer import ReleaseSession, release_session
from acceptance.release_snapshot_fixtures import apply, replace_row
from acceptance.release_snapshot_fixtures import authored_release as authored_release


async def test_gathering_combines_shared_state_with_pinned_authored_rows(
    fresh_migrated_db: str, authored_release: Path, livekit_server: dict[str, str], tmp_path: Path
) -> None:
    replace_row(authored_release, "regions", "fixture_isle", gathering_dc=5)
    nodes_file = authored_release / "gathering_nodes.json"
    nodes = json.loads(nodes_file.read_text())
    [brush] = nodes
    nodes.append({**brush, "id": "fixture_cave_brush", "location_id": "fixture_cave"})
    nodes_file.write_text(json.dumps(nodes))
    first = await apply(fresh_migrated_db)
    async with release_session(livekit_server, tmp_path, "garden", location="fixture_path") as (a, session_a):
        assert session_a["release_id"] == first
        replace_row(authored_release, "regions", "fixture_isle", gathering_dc=9)
        replace_row(authored_release, "gathering_nodes", "fixture_path_brush", respawn_days=4)
        second = await apply(fresh_migrated_db)
        async with release_session(livekit_server, tmp_path, "brush", location="fixture_path") as (b, session_b):
            assert session_b["release_id"] == second
            [before] = await b.request("nodes")
            assert (before["quantity"], before["discovered"], before["respawn_days"]) == (2, False, 4)
            gathered = await a.request("gather", face=20)
            assert (gathered["dc"], gathered["result"], gathered["node_revealed"]) == (
                5,
                "rich_find",
                "fixture_path_brush",
            )
            [changed] = await b.request("nodes")
            assert (changed["quantity"], changed["discovered"], changed["respawn_days"]) == (1, True, 4)
            gathered = await b.request("gather", face=20)
            assert (gathered["dc"], gathered["result"], gathered["node_revealed"]) == (
                9,
                "rich_find",
                "fixture_path_brush",
            )
            [depleted] = await a.request("nodes")
            assert (depleted["quantity"], depleted["discovered"], depleted["respawn_days"]) == (0, True, 2)


async def trade(peer: ReleaseSession, name: str, **arguments: object) -> dict:
    return await peer.request("trade", name=name, arguments=arguments)


async def buy_spear(peer: ReleaseSession) -> None:
    args = {"npc_id": "fixture_ebb", "item_id": "spear_common", "quantity": 1}
    offer = await trade(peer, "purchase_item", **args, offer_id="")
    assert offer["status"] == "offer"
    bought = await trade(peer, "purchase_item", **args, offer_id=offer["offer_id"])
    assert bought["status"] == "purchased"


async def test_merchant_shelf_is_shared_and_keeps_other_release_items(
    fresh_migrated_db: str, authored_release: Path, livekit_server: dict[str, str], tmp_path: Path
) -> None:
    pool = next(
        row
        for row in json.loads((authored_release / "inventory_pools.json").read_text())
        if row["id"] == "fixture_exchange_stock"
    )
    stock = pool["tier_2_items"]
    spear = next(item for item in stock if item["item_id"] == "spear_common")
    spear["quantity_by_settlement"] = {key: [2, 2] for key in spear["quantity_by_settlement"]}
    replace_row(authored_release, "items", "spear_common", name="Copper Spear")
    replace_row(authored_release, "inventory_pools", pool["id"], tier_2_items=stock)
    await apply(fresh_migrated_db)
    async with release_session(livekit_server, tmp_path, "shop-copper", location="fixture_exchange") as (a, _):
        replace_row(authored_release, "items", "spear_common", name="Silver Spear")
        path = authored_release / "items.json"
        items = json.loads(path.read_text())
        new = {**next(row for row in items if row["id"] == "spear_common"), "id": "tide_spear", "name": "Tide Spear"}
        path.write_text(json.dumps([*items, new]))
        replace_row(
            authored_release,
            "inventory_pools",
            pool["id"],
            tier_2_items=[
                *(item for item in stock if item["item_id"] != "dagger_balanced"),
                {**spear, "item_id": new["id"]},
            ],
        )
        await apply(fresh_migrated_db)

        admin = await asyncpg.connect(fresh_migrated_db)
        try:

            async def shelf() -> dict:
                return json.loads(
                    await admin.fetchval(
                        "SELECT data->'current_inventory' FROM merchant_state WHERE npc_id='fixture_ebb'"
                    )
                )

            async with release_session(livekit_server, tmp_path, "shop-silver", location="fixture_exchange") as (b, _):
                fresh = await trade(b, "query_merchant_inventory", npc_id="fixture_ebb", item_name="Tide Spear")
                assert fresh["item_id"] == new["id"] and fresh["in_stock"]
                before = await shelf()
                old = await trade(a, "query_merchant_inventory", npc_id="fixture_ebb", item_name="Copper Spear")
                assert old["name"] == "Copper Spear" and old["in_stock"]
                await buy_spear(a)
                after_a = await shelf()
                assert after_a["spear_common"] == before["spear_common"] - 1
                assert after_a[new["id"]] == before[new["id"]]
                await buy_spear(b)
                after_b = await shelf()
                assert after_b["spear_common"] == after_a["spear_common"] - 1
                assert after_b[new["id"]] == before[new["id"]]
                assert "dagger_balanced" not in after_b
                await a.request("day", day=11)
                await trade(a, "query_merchant_inventory", npc_id="fixture_ebb")
                await b.request("day", day=11)
                await trade(b, "query_merchant_inventory", npc_id="fixture_ebb")
                shared = await shelf()
                assert shared["dagger_balanced"] > 0
                assert shared[new["id"]] == before[new["id"]]
        finally:
            await admin.close()
