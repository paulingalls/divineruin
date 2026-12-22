"""Capture real session hydration through the room publisher."""

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import cast
from uuid import uuid4

from _paid_tests import install_paid_call_guard
from acceptance.seeds import seed_player
from aethos_clock_fixture import fixed_clock
from catalog_fixtures import install_session_catalogs, install_test_catalogs
from livekit.agents import RunContext
from pack_files import town_location
from quest_fixtures import stored_quest_progress
from sample_fixtures import make_mock_room

import db
import db_mutations
import event_types as E
from choir_capstone_probe import choir_session_init
from db_mutations_divine import update_divine_favor
from db_mutations_inventory import credit_player_gold
from db_session_queries import get_session_init_payload
from event_bus import EventBus
from game_events import publish_game_event
from native_transport_probe import session_init_hydration
from onboarding_tools import FINAL_BEAT, advance_onboarding_beat
from session_data import SessionData


@asynccontextmanager
async def seeded_session_inits() -> AsyncIterator[dict[str, dict]]:
    pool = await db.get_pool()
    caster = f"wire-caster-{uuid4()}"
    wanderer = f"wire-wanderer-{uuid4()}"
    try:
        location = town_location()
        await seed_player(
            pool,
            player_id=caster,
            class_="mage",
            location_id=location,
            known_spells=("arcane_bolt", "arcane_fireball"),
        )
        await seed_player(pool, player_id=wanderer, class_="warrior", location_id="")
        await db_mutations.set_player_flag(wanderer, "onboarding_beat", FINAL_BEAT)
        session = SessionData(player_id=wanderer, location_id=location)
        session.onboarding_beat = FINAL_BEAT
        await advance_onboarding_beat._func(cast(RunContext, SimpleNamespace(userdata=session)), "hard")
        await pool.execute(
            "UPDATE players SET data = data || $2::jsonb WHERE player_id = $1",
            caster,
            json.dumps({"deity": "kaelen", "divine_favor": {"patron": "kaelen", "level": 0, "max": 61}}),
        )
        await update_divine_favor(caster, 25)
        async with db.transaction() as conn:
            await db_mutations.update_player_temp_hp(caster, 4, conn=conn)
            await credit_player_gold(caster, 0.1, source="wire_fixture", conn=conn)
        await db_mutations.add_inventory_item(caster, "shortsword_basic", 1, tainted=False)
        await db_mutations.upsert_map_progress(caster, location, [])
        await db_mutations.set_player_quest(caster, "fixture_bell", await stored_quest_progress("fixture_bell", 0))
        with fixed_clock(21):
            night = await get_session_init_payload(caster)
        yield {
            "night": night,
            "caster": await get_session_init_payload(caster),
            "wanderer": await get_session_init_payload(wanderer),
        }
    finally:
        await pool.execute("DELETE FROM players WHERE player_id = ANY($1::text[])", [caster, wanderer])


async def capture(payload: dict) -> str:
    owner = payload["character"]["player_id"]
    room = make_mock_room()
    bus = EventBus()
    await publish_game_event(room, E.SESSION_INIT, payload, bus, destination_identities=[owner])
    (event,) = bus.drain()
    assert event.event_type == E.SESSION_INIT
    assert event.payload == payload
    delivery = room.local_participant.publish_data
    delivery.assert_awaited_once()
    assert delivery.await_args.kwargs["destination_identities"] == [owner]
    return delivery.await_args.args[0].decode()


async def main() -> None:
    install_paid_call_guard()
    install_session_catalogs()
    install_test_catalogs()
    try:
        with fixed_clock():
            await capture_session_packets()
    finally:
        await db.close_all()


async def capture_session_packets() -> None:
    async with seeded_session_inits() as payloads:
        caster = payloads["caster"]["character"]
        packets = {
            **payloads,
            "native": session_init_hydration("native-replay"),
            "choir": await choir_session_init(caster["player_id"]),
        }
        print(json.dumps({case: await capture(payload) for case, payload in packets.items()}))


if __name__ == "__main__":
    asyncio.run(main())
