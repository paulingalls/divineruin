"""Capture inventory through the real room, hydration and REST producers."""

import asyncio
import json
import os
from contextlib import contextmanager
from uuid import uuid4

import httpx
from _paid_tests import install_paid_call_guard
from acceptance._server import mint_server_jwt, start_server
from acceptance.seeds import seed_player
from aethos_clock_fixture import fixed_clock
from catalog_fixtures import install_session_catalogs
from pack_files import town_location
from sample_fixtures import make_mock_room

import db
import event_types as E
from companion_profiles import load_companion_profiles
from db_inventory_snapshot import get_inventory_snapshot
from db_mutations import add_inventory_item, add_player_known_recipe
from db_mutations_inventory import set_equipped_flags
from db_session_queries import get_session_init_payload
from game_events import publish_game_event
from inventory_refresh import publish_inventory
from npcs import load_npcs
from session_data import SessionData


async def main() -> None:
    install_paid_call_guard()
    pool = await db.get_pool()
    owner = f"wire-inventory-{uuid4()}"
    location = town_location()
    room = make_mock_room()
    publish = room.local_participant.publish_data
    session = SessionData(player_id=owner, location_id=location, room=room)
    try:
        await load_companion_profiles()
        await load_npcs()
        await seed_player(pool, player_id=owner, class_="warrior", location_id=location)
        for item, quantity, tainted, provenance in (
            ("shortsword_basic", 2, False, None),
            ("shortsword_basic", 3, False, ""),
            ("shortsword_basic", 5, True, None),
            ("crystal_flask", 1, False, None),
            ("enchanted_stone", 1, False, None),
        ):
            await add_inventory_item(owner, item, quantity, tainted=tainted, stolen_from=provenance)
        async with db.transaction() as conn:
            weapon = ("shortsword_basic", None)
            await set_equipped_flags(owner, weapon, [weapon], conn=conn)

        await pool.execute(
            "UPDATE player_inventory SET data='{}' WHERE player_id=$1 AND item_id='crystal_flask'", owner
        )
        recipe = "wooden_club"
        await add_player_known_recipe(owner, recipe, "field_craft", conn=pool)
        raw = await pool.fetchval("SELECT data FROM recipes WHERE id=$1", recipe)
        for material in json.loads(raw)["materials"]:
            await add_inventory_item(owner, material["material_id"], material["quantity"] + 1, tainted=False)
        await pool.execute("UPDATE players SET inventory_revision=9007199254740992 WHERE player_id=$1", owner)

        snapshot = await get_inventory_snapshot(owner)
        await publish_inventory(session, owner)
        update = publish.await_args.args[0].decode()
        initial = await get_session_init_payload(owner)
        await publish_game_event(room, E.SESSION_INIT, initial, destination_identities=[owner])
        hydration = publish.await_args.args[0].decode()
        with contextmanager(start_server)(os.environ["DATABASE_URL"]) as server:
            headers = {"Authorization": f"Bearer {mint_server_jwt(owner)}"}
            async with httpx.AsyncClient(base_url=server["base_url"], headers=headers) as client:
                response = await client.get("/api/inventory")
                assert response.status_code == 200, response.text
                rest = response.json()
                response = await client.post(
                    "/api/activities", json={"type": "crafting", "parameters": {"recipe_id": recipe}}
                )
                assert response.status_code == 200, response.text
                mutation = response.json()
        assert rest == snapshot
        for packet in (update, hydration):
            envelope = json.loads(packet)
            assert {key: envelope[key] for key in snapshot} == snapshot
        after = await get_inventory_snapshot(owner)
        assert {key: mutation[key] for key in after} == after
        print(json.dumps({"rest": rest, "update": update, "hydration": hydration, "mutation": mutation}))
    finally:
        try:
            await pool.execute("DELETE FROM players WHERE player_id=$1", owner)
        finally:
            await db.close_all()


if __name__ == "__main__":
    install_session_catalogs()
    with fixed_clock():
        asyncio.run(main())
