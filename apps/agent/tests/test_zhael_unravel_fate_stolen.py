import pytest
from _zhael_unravel_fixtures import activate, assert_refused, assert_restored, durable, opening
from _zhael_unravel_fixtures import unravel as unravel
from combat._round_checkpoint_helpers import Fight
from sample_fixtures import published_payloads

from db_inventory_snapshot import get_inventory_snapshot
from db_mutations import add_inventory_item, remove_inventory_item
from db_mutations_inventory import transact_inventory

# Zhael's authored entitlement and unravel fate stolen behavior.
pytestmark = pytest.mark.pack_acceptance


async def test_rewind_restores_marked_stacks_and_removes_new_grants(unravel: Fight) -> None:
    fight = unravel
    owner = fight.ids[0]
    for quantity, mark in enumerate((None, "", "thornwatch", "accord_guild"), 2):
        await add_inventory_item(owner, "oak_wood", quantity, tainted=False, stolen_from=mark, conn=fight.pool)
    await add_inventory_item(owner, "rend_shard", 3, tainted=False, conn=fight.pool)
    old = await opening(fight, 1)
    async with fight.pool.acquire() as conn, conn.transaction():
        for mark, delta in [(None, -1), ("", -1), ("thornwatch", -4), ("accord_guild", -5)]:
            await transact_inventory(owner, "oak_wood", delta, stolen_from=mark, conn=conn)
        await add_inventory_item(owner, "rend_shard", 3, tainted=False, stolen_from="thornwatch", conn=conn)
    await fight.declare()
    await fight.finish_round(3)
    await fight.reload()
    assert (await activate(fight))["round"] == 2
    assert_restored(fight, await durable(fight), old["round_checkpoints"][-1], owner)
    snapshot = await get_inventory_snapshot(owner, conn=fight.pool)
    assert {
        item["stolen_from"]: item["slot_info"]["quantity"] for item in snapshot["inventory"] if item["id"] == "oak_wood"
    } == {None: 2, "": 3, "thornwatch": 4, "accord_guild": 5}
    events = [
        p
        for p in published_payloads(fight.session.room)
        if p["type"] == "inventory_updated" and p["player_id"] == owner
    ]
    assert {key: events[-1][key] for key in snapshot} == snapshot


async def test_provenance_only_replacement_blocks_rewind(unravel: Fight) -> None:
    owner = unravel.ids[0]
    await add_inventory_item(owner, "oak_wood", 3, tainted=False, stolen_from="", conn=unravel.pool)
    await opening(unravel)
    async with unravel.pool.acquire() as conn, conn.transaction():
        assert await remove_inventory_item(owner, "oak_wood", stolen_from="", conn=conn)
        await add_inventory_item(owner, "oak_wood", 3, tainted=False, stolen_from="thornwatch", conn=conn)
    await unravel.reload()
    await assert_refused(unravel, "untouched declaration beat")
