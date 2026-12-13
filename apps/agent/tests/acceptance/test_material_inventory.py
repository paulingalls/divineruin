"""Inventory materials across the database, DM, HUD, and combat boundaries."""

import json

import pytest
from acceptance.seeds import seed_player
from sample_fixtures import make_context

import combat_init
import db
import db_queries
import db_session_queries
from query_tools import _query_info_impl
from world_schema import ContentSchemaError


async def _seed_inventory(pool, player_id, entries):
    await seed_player(pool, player_id=player_id, location_id="fixture_quay")
    for item_id, slot in entries.items():
        await pool.execute(
            "INSERT INTO player_inventory (player_id, item_id, data) VALUES ($1, $2, $3::jsonb)",
            player_id,
            item_id,
            json.dumps(slot),
        )


async def test_material_reaches_inventory_dm_and_session(reset_db_pool):
    pool = await db.get_pool()
    player_id = "material_inventory_listing"
    await _seed_inventory(pool, player_id, {"wolf_pelt": {"quantity": 3, "equipped": False}})

    inventory = await db_queries.get_player_inventory(player_id)
    assert [(row["id"], row["name"], row["type"], row["slot_info"]["quantity"]) for row in inventory] == [
        ("wolf_pelt", "Wolf Pelt", "material", 3)
    ]
    ctx = make_context(player_id, location_id="fixture_quay")
    dm = json.loads(await _query_info_impl(ctx, "inventory"))
    assert [(row["name"], row["type"], row["quantity"]) for row in dm["items"]] == [("Wolf Pelt", "material", 3)]
    payload = await db_session_queries.get_session_init_payload(player_id, world_time=ctx.userdata.world_time)
    assert [(row["name"], row["type"], row["slot_info"]["quantity"]) for row in payload["inventory"]] == [
        ("Wolf Pelt", "material", 3)
    ]


async def test_material_does_not_enter_combat_traits(reset_db_pool):
    pool = await db.get_pool()
    player_id = "material_inventory_combat"
    await _seed_inventory(
        pool,
        player_id,
        {
            "wolf_pelt": {"quantity": 3},
            "shortsword_basic": {"quantity": 1, "equipped": True},
            "stillheart": {"quantity": 1},
        },
    )
    await pool.execute(
        "UPDATE players SET data = jsonb_set(data, '{equipment}', $2::jsonb) WHERE player_id = $1",
        player_id,
        json.dumps(
            {
                "main_hand": {
                    "id": "shortsword_basic",
                    "name": "Shortsword",
                    "damage": "1d6",
                    "damage_type": "piercing",
                    "properties": [],
                }
            }
        ),
    )
    context = make_context(player_id, location_id="fixture_quay")
    result = await combat_init._start_combat_impl(context, "hollow_wisp", "A wisp appears.")
    assert isinstance(result, tuple)
    participant = next(p for p in context.userdata.combat_state.participants if p.id == player_id)
    assert participant.condition_immunities == {"charmed": "Stillheart"}
    assert participant.save_advantages == {"wisdom": "Stillheart"}


@pytest.mark.parametrize(
    "table, identity, path, value, pointer",
    [
        ("items", "hollow_edge_blade", ["effects", "0", "magical"], '"true"', "/effects/0/magical"),
        ("materials_catalog", "wolf_pelt", ["tier"], "true", "/tier"),
    ],
)
async def test_session_inventory_refuses_corrupt_catalog_row(
    reset_db_pool: str, table: str, identity: str, path: list[str], value: str, pointer: str
) -> None:
    pool = await db.get_pool()
    player_id = f"material_inventory_admission_{identity}"
    await _seed_inventory(pool, player_id, {identity: {"quantity": 1}})
    original = await pool.fetchval(f"SELECT data FROM {table} WHERE id = $1", identity)
    assert original is not None
    try:
        await pool.execute(
            f"UPDATE {table} SET data = jsonb_set(data, $2, $3::jsonb, false) WHERE id = $1",
            identity,
            path,
            value,
        )
        context = make_context(player_id, location_id="fixture_quay")
        with pytest.raises(ContentSchemaError) as refusal:
            await db_session_queries.get_session_init_payload(player_id, world_time=context.userdata.world_time)
        assert f"{table}.json: {identity}: {pointer}:" in str(refusal.value)
    finally:
        await pool.execute(f"UPDATE {table} SET data = $2 WHERE id = $1", identity, original)
        await pool.execute("DELETE FROM player_inventory WHERE player_id = $1", player_id)
