"""Gathering nodes are global world state. Provision unique nodes at an otherwise empty location and delete them in finally."""

from __future__ import annotations

import json

import pytest
from acceptance.seeds import seed_player
from livekit.agents.llm import ToolError
from sample_fixtures import FixedRng, make_context, make_mock_room, published_payloads

import db
import db_mutations
import db_queries
import event_types as E
import gathering_tools
import world_regions
from check_payloads import Gather
from check_resolution import skill_modifier
from check_tools import check

pytestmark = pytest.mark.shipped_pack_pending

# Ambient stage: wilderness with a resource_table and NO fixed node (story-002 content).
_AMBIENT = "greyvale_south_road"
# Clean node stage: a seeded greyvale dungeon with no seeded node and no resource_table.
_NODE_STAGE = "greyvale_ruins_inner"


async def _set_skill_tier(pool, player_id: str, skill: str, tier: str) -> None:
    await pool.execute(
        "INSERT INTO skill_advancement "
        "(player_id, skill_id, tier, use_counter, narrative_moment_ready) "
        "VALUES ($1, $2, $3, 0, FALSE) "
        "ON CONFLICT (player_id, skill_id) DO UPDATE SET tier = EXCLUDED.tier",
        player_id,
        skill,
        tier,
    )


async def _insert_node(pool, node_id: str, *, location_id: str, resource_type: str, quantity: int) -> None:
    data = {
        "location_id": location_id,
        "node_type": "salvage_site",  # no gather-skill home → selected as the fallback node
        "resource_type": resource_type,
        "quantity": quantity,
        "discovered": False,
        "respawn_days": 0,
    }
    await pool.execute("INSERT INTO gathering_nodes (id, data) VALUES ($1, $2)", node_id, json.dumps(data))


async def _node_data(pool, node_id: str) -> dict:
    row = await pool.fetchrow("SELECT data FROM gathering_nodes WHERE id = $1", node_id)
    return json.loads(row["data"])


@pytest.mark.parametrize(("face", "tier"), [(20, "rich_find"), (None, "partial")])
async def test_m46c_ambient_forage_grants_materials_and_emits_dice_roll(
    reset_db_pool: str, rolls, face: int | None, tier: str
) -> None:
    pool = await db.get_pool()
    player_id = "cap_m46c_ambient"
    await seed_player(pool, player_id=player_id, location_id=_AMBIENT)
    await _set_skill_tier(pool, player_id, "survival", "expert")

    ctx = make_context(player_id, location_id=_AMBIENT, room=make_mock_room())
    player = await db_queries.get_player(player_id, conn=pool)
    assert player is not None
    modifier = skill_modifier(player, "survival", ally_present=ctx.userdata.allies_present_for(player_id)).value
    face = face if face is not None else 10 - modifier
    original = await pool.fetchval("SELECT data FROM regions WHERE id = 'greyvale'")
    await pool.execute("""UPDATE regions SET data = data || '{"gathering_dc":11}'::jsonb WHERE id = 'greyvale'""")
    try:
        await world_regions.load_regions()
        with rolls({20: face}):
            result = json.loads(await check(ctx, Gather(kind="gather", category="any")))
    finally:
        await pool.execute("UPDATE regions SET data = $1::jsonb WHERE id = 'greyvale'", original)

    assert result["dc"] == 11
    assert result["outcome"] == "success" and result["result"] == tier
    assert result["node_revealed"] is None  # no fixed node at the ambient stage
    assert result["materials"]  # a passing forage yields material
    assert result["inventory_updated"] is True

    # Each granted material id is in player_inventory at the harvested count.
    counts: dict[str, int] = {}
    for mid in result["materials"]:
        counts[mid] = counts.get(mid, 0) + 1
    for mid, qty in counts.items():
        item = await db_queries.get_inventory_item(player_id, mid, conn=pool)
        assert item is not None and item["quantity"] == qty

    dice = [e for e in published_payloads(ctx.userdata.room) if e.get("type") == E.DICE_ROLL]
    [packet] = dice
    assert packet["roll_type"] == "gathering_check" and packet["success"] is True
    assert (packet["roll"], packet["modifier"], packet["total"]) == (face, modifier, face + modifier)
    assert (result["roll"], result["total"]) == (face, face + modifier)
    assert (result["total"] >= result["dc"]) is (tier != "partial")
    assert (packet["dramatic"], packet["context"]) == (result["dramatic"], result["context"])


async def test_m46c_rich_find_discovers_and_depletes_node(reset_db_pool: str) -> None:
    pool = await db.get_pool()
    player_id = "cap_m46c_node"
    node_id = "cap_m46c_node_salvage"
    await seed_player(pool, player_id=player_id, location_id=_NODE_STAGE)
    await _set_skill_tier(pool, player_id, "survival", "expert")
    await _insert_node(pool, node_id, location_id=_NODE_STAGE, resource_type="iron_ore", quantity=2)
    try:
        ctx = make_context(player_id, location_id=_NODE_STAGE, room=make_mock_room())
        result = json.loads(await gathering_tools._check_gather_impl(ctx, "", rng=FixedRng(20)))

        assert result["discovery"] is True
        assert result["node_revealed"] == node_id
        assert result["inventory_updated"] is True

        node = await _node_data(pool, node_id)
        assert node["discovered"] is True
        assert node["quantity"] == 1  # 2 - 1 depleted by the gather

        item = await db_queries.get_inventory_item(player_id, "iron_ore", conn=pool)
        assert item is not None and item["quantity"] == result["materials"].count("iron_ore")
    finally:
        await pool.execute("DELETE FROM gathering_nodes WHERE id = $1", node_id)


async def test_m46c_node_and_grant_roll_back_together(reset_db_pool: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail after a successful inventory grant so only real rollback can restore the node and remove the item."""
    pool = await db.get_pool()
    player_id = "cap_m46c_rollback"
    node_id = "cap_m46c_rollback_salvage"
    await seed_player(pool, player_id=player_id, location_id=_NODE_STAGE)
    await _set_skill_tier(pool, player_id, "survival", "expert")
    await _insert_node(pool, node_id, location_id=_NODE_STAGE, resource_type="iron_ore", quantity=2)

    add_inventory_item = db_mutations.add_inventory_item

    async def fail_after_grant(*args, **kwargs):
        await add_inventory_item(*args, **kwargs)
        raise RuntimeError("injected post-grant failure")

    monkeypatch.setattr(db_mutations, "add_inventory_item", fail_after_grant)

    try:
        ctx = make_context(player_id, location_id=_NODE_STAGE, room=make_mock_room())
        with pytest.raises(RuntimeError, match="injected post-grant failure"):
            await gathering_tools._check_gather_impl(ctx, "", rng=FixedRng(20))

        node = await _node_data(pool, node_id)
        assert node["discovered"] is False
        assert node["quantity"] == 2
        assert await db_queries.get_inventory_item(player_id, "iron_ore", conn=pool) is None
    finally:
        await pool.execute("DELETE FROM gathering_nodes WHERE id = $1", node_id)


async def test_m46c_depleted_node_is_no_longer_forageable(reset_db_pool: str) -> None:
    pool = await db.get_pool()
    player_id = "cap_m46c_deplete"
    node_id = "cap_m46c_deplete_salvage"
    await seed_player(pool, player_id=player_id, location_id=_NODE_STAGE)
    await _set_skill_tier(pool, player_id, "survival", "expert")
    await _insert_node(pool, node_id, location_id=_NODE_STAGE, resource_type="iron_ore", quantity=1)
    try:
        ctx = make_context(player_id, location_id=_NODE_STAGE, room=make_mock_room())
        # First rich-find gather drains the node 1 → 0.
        first = json.loads(await gathering_tools._check_gather_impl(ctx, "", rng=FixedRng(20)))
        assert first["node_revealed"] == node_id
        assert (await _node_data(pool, node_id))["quantity"] == 0

        # No available node (quantity 0 → filtered) and the dungeon has no resource_table → no forage.
        with pytest.raises(ToolError, match="forage"):
            await gathering_tools._check_gather_impl(ctx, "", rng=FixedRng(20))
    finally:
        await pool.execute("DELETE FROM gathering_nodes WHERE id = $1", node_id)
