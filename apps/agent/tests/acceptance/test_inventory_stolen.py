# proof-family: npc-workspaces
"""Stack provenance through the registered inventory tools and committed packets."""

import json
from datetime import UTC, datetime

from acceptance.test_inventory_taint import InventoryHarness, assert_published
from acceptance.test_inventory_taint import mock_combat_agent_factory as mock_combat_agent_factory

import db
from creation_rules import build_character_data
from db_inventory_snapshot import get_inventory_snapshot
from db_mutations import add_inventory_item
from db_mutations_inventory import transact_inventory

ITEM = "shortsword_basic"
MARKS = (None, "", "fixture_tidemenders_circle", "fixture_lamplighters")


async def test_registered_equip_selects_one_provenance(reset_db_pool) -> None:
    h = await InventoryHarness().start_inventory()
    try:
        pid = h.players[0]
        character = build_character_data("Vale", "human", "warrior", "kaelen", "", created_at=datetime.now(UTC))
        await h.pool.execute("UPDATE players SET data=data || $2::jsonb WHERE player_id=$1", pid, json.dumps(character))
        quantities = dict(zip(MARKS, (3, 5, 7, 11), strict=True))
        for mark, quantity in quantities.items():
            await add_inventory_item(pid, ITEM, quantity, tainted=False, stolen_from=mark)
        facts = await h.command("query_info", {"kind": "inventory"})
        items = {item["stolen_from"]: item for item in facts["items"] if item["id"] == ITEM}
        assert {mark: item["quantity"] for mark, item in items.items()} == quantities
        assert items[""]["provenance"] == "Stolen, no faction"
        assert items["fixture_tidemenders_circle"]["provenance"] == "Stolen from fixture_tidemenders_circle"
        for mark in (None, "fixture_tidemenders_circle", ""):
            receipt = await h.command(
                "transact", {"action": "equip", "delta": 0, "item_id": items[mark]["transact_item_id"]}
            )
            assert receipt["stolen_from"] == mark
            rows = await h.pool.fetch(
                "SELECT stolen_from,data FROM player_inventory WHERE player_id=$1 AND item_id=$2", pid, ITEM
            )
            assert {r["stolen_from"]: json.loads(r["data"]) for r in rows} == {
                key: {"quantity": quantity, "equipped": key == mark} for key, quantity in quantities.items()
            }
            await assert_published(h)
        for delta, remaining in [(-1, 6), (-6, 0)]:
            receipt = await h.command(
                "transact",
                {
                    "action": "exchange",
                    "delta": delta,
                    "item_id": items["fixture_tidemenders_circle"]["transact_item_id"],
                },
            )
            assert receipt["stolen_from"] == "fixture_tidemenders_circle" and receipt["quantity"] == remaining
            await assert_published(h)
        await add_inventory_item(pid, ITEM, 13, tainted=True, stolen_from="fixture_lamplighters")
        tainted = next(
            item
            for item in (await h.command("query_info", {"kind": "inventory"}))["items"]
            if item["id"] == ITEM and item["tainted"]
        )
        before = await get_inventory_snapshot(pid)
        refusal = await h.command(
            "transact", {"action": "equip", "delta": 0, "item_id": tainted["transact_item_id"]}, error=True
        )
        assert "Cleanse your tainted gear" in refusal
        assert await get_inventory_snapshot(pid) == before
        for selector in (tainted["transact_item_id"], items["fixture_tidemenders_circle"]["transact_item_id"]):
            refusal = await h.command("transact", {"action": "exchange", "delta": 1, "item_id": selector}, error=True)
            assert "Gains take a catalog item_id" in refusal
        assert await get_inventory_snapshot(pid) == before
        other_weapon = "dagger_balanced"
        await add_inventory_item(pid, other_weapon, 1, tainted=False)
        await h.command("transact", {"action": "equip", "delta": 0, "item_id": other_weapon})
        equipment = await h.pool.fetch(
            "SELECT item_id,tainted,stolen_from,data FROM player_inventory WHERE player_id=$1", pid
        )
        holdings = {(r["item_id"], r["tainted"], r["stolen_from"]): json.loads(r["data"]) for r in equipment}
        assert holdings[("greataxe_basic", False, None)] == {"quantity": 1, "equipped": False}
        assert (ITEM, False, "fixture_tidemenders_circle") not in holdings
        assert {key for key, slot in holdings.items() if slot["equipped"]} == {(other_weapon, False, None)}
        await assert_published(h)
    finally:
        await h.close()


async def test_mutation_spends_only_selected_owner_taint_and_provenance(reset_db_pool) -> None:
    h = await InventoryHarness().start_inventory()
    try:
        pid = h.players[0]
        other = f"{pid}_other"
        h.players.append(other)
        await h.pool.execute("INSERT INTO players (player_id,data) VALUES ($1,'{}')", other)
        await add_inventory_item(other, ITEM, 19, tainted=False, stolen_from="fixture_tidemenders_circle")
        for tainted in (False, True):
            for quantity, mark in enumerate(MARKS, 2):
                await add_inventory_item(pid, ITEM, quantity, tainted=tainted, stolen_from=mark)
        select = """SELECT player_id,tainted,stolen_from,data FROM player_inventory
            WHERE player_id=ANY($1) AND item_id=$2"""
        expected = {
            (row["player_id"], row["tainted"], row["stolen_from"]): json.loads(row["data"])
            for row in await h.pool.fetch(select, h.players, ITEM)
        }
        for tainted in (False, True):
            for mark in MARKS:
                key = (pid, tainted, mark)
                for delta in (-1, -10):
                    remaining = max(0, expected[key]["quantity"] + delta)
                    async with db.transaction() as conn:
                        assert (
                            await transact_inventory(pid, ITEM, delta, tainted=tainted, stolen_from=mark, conn=conn)
                            == remaining
                        )
                    if remaining:
                        expected[key]["quantity"] = remaining
                    else:
                        del expected[key]
                    assert {
                        (row["player_id"], row["tainted"], row["stolen_from"]): json.loads(row["data"])
                        for row in await h.pool.fetch(select, h.players, ITEM)
                    } == expected
    finally:
        await h.close()


async def test_marked_portable_lab_grants_workspace_and_spare_slot(reset_db_pool) -> None:
    h = await InventoryHarness().start_inventory(class_="artificer")
    try:
        pid = h.players[0]
        await add_inventory_item(
            pid, "artificers_portable_lab", 1, tainted=False, stolen_from="fixture_tidemenders_circle"
        )
        await add_inventory_item(pid, "oak_wood", 3, tainted=False)
        await h.pool.execute(
            """INSERT INTO player_known_recipes(player_id,recipe_id,learned_via)
            VALUES($1,'wooden_club','experimentation')""",
            pid,
        )
        workspace = await h.command("query_info", {"kind": "workspaces"})
        assert {"workshop", "laboratory"} <= set(workspace["accessible"])
        for slot in ("crafting", "training"):
            receipt = await h.command("begin_activity", {"activity": {"kind": "crafting", "recipe_id": "wooden_club"}})
            assert (
                await h.pool.fetchval("SELECT data->>'slot' FROM async_activities WHERE id=$1", receipt["activity_id"])
                == slot
            )
    finally:
        await h.pool.execute("DELETE FROM async_activities WHERE player_id=$1", h.players[0])
        await h.close()
