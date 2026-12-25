"""Capture real session hydration through the room publisher."""

import asyncio
import json
import os
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, redirect_stdout
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from _paid_tests import install_paid_call_guard
from acceptance._seed_snapshot import seed_local_release
from acceptance.seeds import seed_player
from aethos_clock_fixture import fixed_clock
from catalog_fixtures import install_session_catalogs, install_test_catalogs
from creation_stage_fixture import enter_creation
from livekit.agents import RunContext
from pack_files import town_location
from quest_fixtures import stored_quest_progress
from sample_fixtures import make_mock_room

import db
import db_mutations
import event_types as E
from choir_capstone_probe import choir_session_init
from creation_tools import finalize_character
from db_mutations_divine import update_divine_favor
from db_mutations_inventory import credit_player_gold
from db_session_queries import get_session_init_payload
from event_bus import EventBus
from game_events import publish_game_event
from guided_scene import opening_scene
from guided_scene_agent import GuidedSceneAgent
from guided_scene_tools import advance_guided_beat
from native_transport_probe import session_init_hydration
from session_data import CreationState, SessionData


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
        from acceptance.first_episode_harness import store_opening_progress

        opening = await opening_scene()
        assert opening is not None
        meeting = next(beat for beat in opening["guided"]["beats"] if beat.get("kind") == "companion_meeting")
        await store_opening_progress(wanderer, meeting["id"])
        session = SessionData(player_id=wanderer, location_id=location)
        agent = GuidedSceneAgent(opening, meeting["id"])
        context = SimpleNamespace(userdata=session, session=SimpleNamespace(current_agent=agent))
        await advance_guided_beat._func(cast(RunContext, context), "hard")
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
            packets = await capture_session_packets()
            await db.close_all()
            packets.update(await capture_pinned_creation())
            print(json.dumps(packets))
    finally:
        await db.close_all()


async def capture_session_packets() -> dict[str, str]:
    async with seeded_session_inits() as payloads:
        caster = payloads["caster"]["character"]
        packets = {
            **payloads,
            "native": session_init_hydration("native-replay"),
            "choir": await choir_session_init(caster["player_id"]),
        }
        return {case: await capture(payload) for case, payload in packets.items()}


async def capture_pinned_creation() -> dict[str, str]:
    from production_preflight import load_catalogs

    with redirect_stdout(sys.stderr):
        await seed_local_release(os.environ["DATABASE_URL"])
    assert await db.pin_content_release() is not None
    await load_catalogs("agent")
    room = make_mock_room()
    session = SessionData(
        player_id=f"wire-creation-{uuid4()}",
        location_id="",
        room=room,
        creation_state=CreationState(class_choice="warrior", name="Rowan"),
    )
    await enter_creation(session)
    with patch("creation_tools.generate_player_portrait", new=AsyncMock()):
        await finalize_character._func(cast(RunContext, SimpleNamespace(userdata=session)))
        await asyncio.sleep(0)

    captures = {}
    for call in room.local_participant.publish_data.await_args_list:
        raw = call.args[0].decode()
        kind = json.loads(raw)["type"]
        if kind in (E.SET_MUSIC_STATE, E.SESSION_INIT):
            captures[kind] = raw
    assert list(captures) == [E.SET_MUSIC_STATE, E.SESSION_INIT]
    return {"creation_cue": captures[E.SET_MUSIC_STATE], "creation_init": captures[E.SESSION_INIT]}


if __name__ == "__main__":
    asyncio.run(main())
