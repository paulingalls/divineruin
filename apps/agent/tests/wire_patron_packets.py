"""Capture patron packets from the real fixture-pack session and update producers."""

import asyncio
import json
from uuid import uuid4

from _paid_tests import install_paid_call_guard
from aethos_clock_fixture import fixed_clock
from catalog_fixtures import install_session_catalogs


async def main() -> None:
    install_paid_call_guard()

    from acceptance.seeds import seed_player
    from pack_files import town_location
    from sample_fixtures import make_mock_room

    import db
    import event_types as E
    from companion_profiles import load_companion_profiles
    from db_mutations_divine import update_divine_favor
    from db_session_queries import get_session_init_payload
    from game_events import publish_game_event
    from npcs import load_npcs
    from patron_ability_events import publish_patron_abilities
    from patron_gift_tools import write_state
    from world_schema import schema_row_errors, schema_validator

    pool = await db.get_pool()
    follower, patronless = (f"wire-patron-{uuid4()}" for _ in range(2))
    room = make_mock_room()
    publish = room.local_participant.publish_data
    validator = schema_validator("wire/patron_snapshot.schema.json")

    def capture(player_id: str) -> str:
        call = publish.await_args
        assert call is not None and call.kwargs["destination_identities"] == [player_id]
        publish.reset_mock()
        return call.args[0].decode()

    packets = {}
    try:
        await load_companion_profiles()
        await load_npcs()
        for player_id in (follower, patronless):
            await seed_player(pool, player_id=player_id, class_="warrior", location_id=town_location())
        await pool.execute(
            "UPDATE players SET data = data || $2::jsonb WHERE player_id = $1",
            follower,
            json.dumps({"divine_favor": {"patron": "kaelen", "level": 0, "max": 61}}),
        )
        await update_divine_favor(follower, 25)

        for label, player_id in (("initial", follower), ("patronless", patronless)):
            payload = await get_session_init_payload(player_id)
            await publish_game_event(room, E.SESSION_INIT, payload, destination_identities=[player_id])
            serialized = capture(player_id)
            packet = json.loads(serialized)
            projection = {
                "player_id": packet["character"]["player_id"],
                "patron_revision": packet["patron_revision"],
                "divine_favor": packet["character"].get("divine_favor"),
                "abilities": packet["abilities"],
            }
            packets[label] = serialized, schema_row_errors(validator, projection)

        async with db.transaction() as conn:
            await update_divine_favor(follower, 46, conn=conn)
            await write_state(follower, {"spent": True}, gift_id="kaelen_battle_cry_of_the_ironhand", conn=conn)
        await publish_patron_abilities(room, follower)
        serialized = capture(follower)
        update = json.loads(serialized)
        packets["update"] = serialized, schema_row_errors(validator, update)
        update["abilities"][0]["recharge"] = "per_encounter"
        packets["invalidRecharge"] = json.dumps(update), schema_row_errors(validator, update)
    finally:
        try:
            await pool.execute("DELETE FROM players WHERE player_id = ANY($1::text[])", [follower, patronless])
        finally:
            await db.close_all()
    print(json.dumps(packets))


if __name__ == "__main__":
    install_session_catalogs()
    with fixed_clock():
        asyncio.run(main())
