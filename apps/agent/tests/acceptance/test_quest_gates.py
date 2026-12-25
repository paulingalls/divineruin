# proof-family: world
"""Player quest starts through registered tools in the fixture pack."""

import json

import pytest
from _kismet_fate_fixtures import game_tools
from acceptance._gate_party import connect_gate_party
from acceptance._seed_snapshot import local_release as local_release
from acceptance.seeds import seed_player
from livekit.agents.llm import ToolError
from sample_fixtures import make_context, make_mock_room, published_payloads

import db
import db_mutations
import db_queries
import db_quest_queries
import event_types as E
from hollowed_hallucinations import HallucinationSelections
from movement_tools import move_player
from query_tools import query_info
from quest_tools import update_quest
from scene_tools import enter_location
from warm_layer import gather_warm_layer

QUEST = "fixture_bell"
GIVER = "fixture_guide"
QUAY = "fixture_quay"
CAVE = "fixture_cave"
OFFER = {"id": QUEST, "name": "The Tide Bell"}


@pytest.fixture
async def walker(reset_db_pool, local_release, set_aethos_clock):
    set_aethos_clock(12)
    pool = await db.get_pool()
    player = "fixture_quest_gate_walker"
    await seed_player(pool, player_id=player, location_id=CAVE)
    session = make_context(player, location_id=CAVE, room=make_mock_room()).userdata
    yield pool, player, session, game_tools(session, update_quest, enter_location, query_info, move_player)
    await pool.execute("DELETE FROM public.players WHERE player_id=$1", player)


async def test_absent_giver_refuses_without_starting(walker):
    _, player, session, call = walker
    session.location_id = "fixture_smithy"
    scene = await call("enter_location", location_id=session.location_id)
    assert scene["npcs"] and all("quest_offers" not in npc for npc in scene["npcs"])
    with pytest.raises(ToolError, match="Neri") as refusal:
        await call("update_quest", quest_id=QUEST, new_stage_id=0)
    assert GIVER not in str(refusal.value)
    assert await db_quest_queries.get_player_quest(player, QUEST) is None
    assert not session.session_quests_progressed
    assert not [packet for packet in published_payloads(session.room) if packet["type"] == E.QUEST_UPDATED]


async def test_quest_offer_belongs_to_present_giver_and_disappears_on_start(walker):
    _, player, session, call = walker
    remote = await call("enter_location", location_id=QUAY)
    assert all("quest_offers" not in npc for npc in remote["npcs"])
    session.location_id = QUAY
    scene = await call("enter_location", location_id=QUAY)
    assert [npc["id"] for npc in scene["npcs"] if OFFER in npc.get("quest_offers", [])] == [GIVER]
    npc = await call("query_info", kind="npc", target_id=GIVER)
    offer = next(offer for offer in npc["quest_offers"] if offer == OFFER)
    warm = await gather_warm_layer(session, player, object(), HallucinationSelections())
    assert warm is not None and "Neri offers The Tide Bell (fixture_bell)" in warm.text
    receipt = await call("update_quest", quest_id=offer["id"], new_stage_id=0)
    assert receipt["new_stage"] == 0
    progress = await db_quest_queries.get_player_quest(player, QUEST)
    assert progress is not None and progress["stage_id"] == "fixture_find_bell"
    assert session.session_quests_progressed == [QUEST]
    [event] = [packet for packet in published_payloads(session.room) if packet["type"] == E.QUEST_UPDATED]
    assert (event["quest_id"], event["new_stage"]) == (QUEST, 0)
    warm = await gather_warm_layer(session, player, object(), HallucinationSelections())
    assert warm is not None and "Neri offers The Tide Bell (fixture_bell)" not in warm.text
    assert OFFER not in (await call("query_info", kind="npc", target_id=GIVER))["quest_offers"]


async def test_present_party_gates_start_and_missing_guest_catches_up_on_paid_advance(walker, monkeypatch):
    pool, host, session, call = walker
    quest_id = "fixture_beacon_watch"
    session.location_id = QUAY
    await pool.execute(
        "UPDATE public.players SET data=jsonb_set(data, '{location_id}', to_jsonb($2::text)) WHERE player_id=$1",
        host,
        QUAY,
    )
    guest = await seed_player(pool, player_id="fixture_quest_gate_guest", location_id=QUAY)
    lamps = "fixture_lamp_rounds"
    guest_solo = make_context(guest, location_id=QUAY).userdata
    assert (await game_tools(guest_solo, update_quest)("update_quest", quest_id=lamps, new_stage_id=0))[
        "new_stage"
    ] == 0
    original = await pool.fetchval("SELECT data FROM quests WHERE id=$1", quest_id)
    authored = json.loads(original)
    authored["prerequisite"] = {
        "all": [
            {"player_flag": "companion_met"},
            {"any": [{"item": "fixture_bell_token"}, {"level_at_least": 15}]},
        ]
    }
    await pool.execute("UPDATE quests SET data=$2::jsonb WHERE id=$1", quest_id, json.dumps(authored))
    lifecycle, participant = await connect_gate_party(session, host, guest, monkeypatch)
    try:
        await db_mutations.set_player_flag(host, "companion_met", True)
        await db_mutations.add_inventory_item(guest, "fixture_bell_token", 1, tainted=False)
        before = await db_queries.get_player_inventory(host)
        offers = await call("query_info", kind="npc", target_id=GIVER)
        offer = next(offer for offer in offers["quest_offers"] if offer["id"] == quest_id)

        offer_text = f"{offer['name']} ({quest_id})"
        scene = await call("enter_location", location_id=QUAY)
        [giver] = [npc for npc in scene["npcs"] if npc["id"] == GIVER]
        assert offer in giver["quest_offers"]
        warm = await gather_warm_layer(session, host, object(), HallucinationSelections())
        assert warm is not None and offer_text in warm.text

        lifecycle._on_disconnected(participant)
        scene = await call("enter_location", location_id=QUAY)
        [giver] = [npc for npc in scene["npcs"] if npc["id"] == GIVER]
        assert offer not in giver.get("quest_offers", [])
        warm = await gather_warm_layer(session, host, object(), HallucinationSelections())
        assert warm is not None and offer_text not in warm.text
        assert offer not in (await call("query_info", kind="npc", target_id=GIVER))["quest_offers"]
        with pytest.raises(ToolError, match=r"^The time for this quest has not come yet\.$"):
            await call("update_quest", quest_id=quest_id, new_stage_id=0)
        assert await db_quest_queries.get_player_quest(host, quest_id) is None
        assert await db_quest_queries.get_player_quest(guest, quest_id) is None
        assert await db_queries.get_player_inventory(host) == before
        assert not session.session_quests_progressed
        assert not [packet for packet in published_payloads(session.room) if packet["type"] == E.QUEST_UPDATED]

        lifecycle._on_connected(participant)
        generation = await lifecycle.authorize(guest)
        assert generation is not None
        assert (await call("update_quest", quest_id=offer["id"], new_stage_id=0))["new_stage"] == 0
        with session._bind_authenticated_actor(guest, generation, lifecycle.require_authorized):
            npc = await call("query_info", kind="npc", target_id=GIVER)
            scene = await call("enter_location", location_id=QUAY)
        [scene_giver] = [row for row in scene["npcs"] if row["id"] == GIVER]
        for reading in (npc, scene_giver):
            offered = {entry["id"] for entry in reading["quest_offers"]}
            assert quest_id not in offered and lamps in offered
        assert await db_quest_queries.get_player_quest(guest, quest_id) is None
        await db_mutations.remove_inventory_item(guest, "fixture_bell_token")
        assert (await call("move_player", destination_id="fixture_road"))["moved"]

        receipt = await call("update_quest", quest_id=quest_id, new_stage_id=1)
        assert receipt["new_stage"] == 1 and receipt["rewards_applied"]
        for player in (host, guest):
            progress = await db_quest_queries.get_player_quest(player, quest_id)
            assert progress is not None and progress["stage_id"] == "fixture_end_watch"
        packets = published_payloads(session.room)
        assert any(p["type"] == E.XP_AWARDED and p["player_id"] == guest for p in packets)
        assert any(p["type"] == E.QUEST_UPDATED and p["new_stage"] == 1 and guest in p["members"] for p in packets)

        assert (await call("update_quest", quest_id=quest_id, new_stage_id=2))["completed"]
        await db_mutations.add_inventory_item(guest, "fixture_bell_token", 1, tainted=False)
        assert (await call("move_player", destination_id=QUAY))["moved"]
        assert offer not in (await call("query_info", kind="npc", target_id=GIVER))["quest_offers"]
    finally:
        await lifecycle.aclose()
        await pool.execute("UPDATE quests SET data=$2::jsonb WHERE id=$1", quest_id, original)
        await pool.execute("DELETE FROM public.players WHERE player_id=$1", guest)
