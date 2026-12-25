# proof-family: world
"""Quest effects at content admission and the registered gameplay boundary."""

import asyncio
import json
from uuid import uuid4

import pytest
from _kismet_fate_fixtures import game_tools
from acceptance._gate_party import connect_gate_party
from acceptance._seed_snapshot import local_release as local_release
from acceptance.seeds import seed_player
from authored_event_fixture import authored_event, install_events
from content_check import load_tree, validate_rows  # type: ignore[import-not-found]
from livekit.agents.llm import ToolError
from pack_files import pack_file
from sample_fixtures import make_context, make_mock_room, published_payloads

import aethos_clock
import db
import db_mutations
import db_queries
import db_quest_queries
import world_effects
from hollowed_hallucinations import HallucinationSelections
from movement_tools import move_player
from query_tools import query_info
from quest_tools import update_quest
from scene_tools import enter_location
from warm_layer import gather_warm_layer


@pytest.mark.parametrize(
    "effect, diagnostic",
    [
        ("unknown:demo", "Unknown world effect"),
        ("set_flag:broken", "Malformed"),
        ("guide_disposition 1", "Unknown world effect"),
        ("absent_disposition +1", "unknown disposition target"),
        ("fixture_faction_reputation absent", "Unknown reputation"),
        ("absent_reputation completed_faction_quest", "unknown faction"),
        ("event:god_whisper:player_patron", "Unknown world effect"),
        ("set_world_flag:season", "Invalid world flag"),
        ("set_world_flag:", "Invalid world flag"),
        ("set_world_flag:beat:demo", "Invalid world flag"),
        ("unlock_location:fixture_quay:extra", "Invalid"),
        ("unlock_location:absent", "unknown location"),
        ("unlock_location:fixture_quay", "world_flag"),
        ("offer_quest:absent", "unknown quest"),
        ("move_npc:fixture_guide:fixture_signal_loft:extra", "Invalid move_npc"),
        ("move_npc:absent:fixture_signal_loft", "unknown NPC"),
        ("move_npc:fixture_guide:absent", "unknown location"),
        ("move_npc:fixture_rook:fixture_signal_loft", "companion"),
        ("move_npc:fixture_umi:fixture_signal_loft", "itinerary"),
        ("move_npc:fixture_artisan:fixture_signal_loft", "stock"),
        ("move_npc:fixture_guide:fixture_quay", "more than one move destination"),
    ],
)
@pytest.mark.parametrize("option", [False, True])
def test_content_check_names_invalid_effect(effect, diagnostic, option):
    rows, errors = load_tree(pack_file(""))
    assert not errors
    quest = next(row for row in rows["quests.json"] if row["id"] == "fixture_bell")
    stage = quest["stages"][0]
    if option:
        stage["completion_conditions"] = {
            "type": "decision_made",
            "decision": "Choose.",
            "options": {"ring": {"description": "Ring it.", "effects": [effect]}},
        }
        path = "stages[0].completion_conditions.options.ring.effects[0]"
    else:
        stage.setdefault("on_complete", {})["world_effects"] = [effect]
        path = "stages[0].on_complete.world_effects[0]"
    errors, _ = validate_rows(rows, check_assets=False)
    assert any(f"quests.json: fixture_bell: {path}" in error and diagnostic in error for error in errors), errors


GUIDE = "fixture_guide"
QUAY = "fixture_quay"
PATH = "fixture_path"
PIER = "fixture_tide_pier"
LOFT = "fixture_signal_loft"
RAISE = "fixture_raise_signal"
CHOICE = "fixture_signal_choice"
WATCH = "fixture_signal_watch"
OFFER = {"id": WATCH, "name": "Watch the Signal"}
READY = "fixture_signal_ready"
OPEN = "fixture_pier_open"
LOFT_OPEN = "fixture_loft_open"
DELAYED = "fixture_signal_delayed"
FLAGS = [READY, OPEN, LOFT_OPEN, DELAYED]
PIER_CUE = "The pier gate swings wide."
LOFT_CUE = "The loft latch clicks open."
REPUTATION = "fixture_tidemenders_circle_reputation completed_faction_quest"


def test_content_check_refuses_conflicting_moves_from_a_retired_quest():
    rows, errors = load_tree(pack_file(""))
    assert not errors
    retired = next(row for row in rows["quests.json"] if row["id"] == RAISE)
    retired["retired"] = {}
    bell = next(row for row in rows["quests.json"] if row["id"] == "fixture_bell")
    bell["stages"][0].setdefault("on_complete", {})["world_effects"] = [f"move_npc:{GUIDE}:{QUAY}"]

    errors, _ = validate_rows(rows, check_assets=False)
    for quest_id, effect_index in ((RAISE, 4), ("fixture_bell", 0)):
        path = f"quests.json: {quest_id}: stages[0].on_complete.world_effects[{effect_index}]"
        diagnostic = f"NPC {GUIDE!r} has more than one move destination"
        assert any(path in error and diagnostic in error for error in errors), errors


def tools(session):
    return game_tools(session, update_quest, enter_location, query_info, move_player)


@pytest.fixture
async def world(reset_db_pool, local_release, set_aethos_clock, monkeypatch):
    set_aethos_clock(12)
    monkeypatch.setenv("CONTENT_CACHE_PREFIX", f"effects-{uuid4().hex}:")
    pool = await db.get_pool()
    players = []

    async def new_session(location=QUAY):
        player = await seed_player(pool, player_id=f"effects_{uuid4().hex}", location_id=location)
        players.append(player)
        session = make_context(player, location_id=location, room=make_mock_room()).userdata
        return player, session, tools(session)

    yield pool, new_session
    await pool.execute("DELETE FROM public.players WHERE player_id=ANY($1::text[])", players)
    await pool.execute("DELETE FROM public.npc_moves WHERE npc_id=$1", GUIDE)
    await pool.execute("DELETE FROM public.world_flags WHERE flag_name=ANY($1::text[])", FLAGS)


async def flags(conn):
    rows = await conn.fetch(
        "SELECT flag_name, data->>'value' AS value FROM public.world_flags WHERE flag_name=ANY($1::text[])", FLAGS
    )
    return {row["flag_name"]: row["value"] for row in rows}


async def move_destination(conn):
    return await conn.fetchval("SELECT location_id FROM public.npc_moves WHERE npc_id = $1", GUIDE)


async def advance(call, quest=RAISE, stage=1, option=None):
    args = {"quest_id": quest, "new_stage_id": stage}
    if option is not None:
        args["option_id"] = option
    return await call("update_quest", **args)


async def test_stage_arrival_opens_the_world_and_only_the_earning_party_gets_the_offer(world, set_aethos_clock):
    pool, new_session = world
    host, _, call = await new_session()
    await advance(call, stage=0)
    arrival = await call("move_player", destination_id=PATH)
    [receipt] = arrival["quest_updates"]
    assert receipt["completed"]
    assert receipt["gate_openings"]["lines"] == [PIER_CUE, LOFT_CUE]
    assert "gate_openings" not in arrival
    assert await flags(pool) == {READY: "true", OPEN: "true", LOFT_OPEN: "true"}

    outsider, _, other = await new_session(PATH)
    assert (await other("move_player", destination_id=PIER))["moved"]
    assert (await other("move_player", destination_id=LOFT))["moved"]
    assert "quest_offers" not in await other("enter_location", location_id=LOFT)
    with pytest.raises(ToolError, match="isn't here right now"):
        await advance(other, WATCH, 0)

    rejoined = make_context(host, location_id=PATH, room=make_mock_room()).userdata
    resumed = tools(rejoined)
    scene = await resumed("enter_location", location_id=PATH)
    assert scene["npcs"] == []
    assert scene["quest_offers"] == [OFFER]
    with pytest.raises(ToolError, match="isn't here right now"):
        await advance(resumed, CHOICE, 0)
    assert "gate_openings" not in scene
    warm = await gather_warm_layer(rejoined, host, object(), HallucinationSelections())
    assert warm is not None and warm.text.count("Watch the Signal (fixture_signal_watch)") == 1
    assert await db_quest_queries.get_player_quest(host, WATCH) is None
    assert await db_quest_queries.get_player_quest(outsider, WATCH) is None
    assert (await advance(resumed, scene["quest_offers"][0]["id"], 0))["new_stage"] == 0
    progress = await db_quest_queries.get_player_quest(host, WATCH)
    assert progress is not None and progress["stage_id"] == "watch_signal"
    assert "quest_offers" not in await resumed("enter_location", location_id=PATH)

    first_instant = aethos_clock.now()
    set_aethos_clock(13)
    _, _, late = await new_session(LOFT)
    await advance(late, stage=0)
    assert "gate_openings" not in await advance(late)
    assert GUIDE in {npc["id"] for npc in await db_queries.get_npcs_at_location(LOFT, instant=first_instant)}


async def test_option_and_chained_stage_keep_ordered_cues_and_offer_after_handoff(world, monkeypatch):
    pool, new_session = world
    host, session, call = await new_session()
    guest, _, _ = await new_session()
    lifecycle, _ = await connect_gate_party(session, host, guest, monkeypatch)
    generation = await lifecycle.authorize(guest)
    assert generation is not None

    await advance(call, CHOICE, 0)
    await call("move_player", destination_id=PATH)
    assert (await call("move_player", destination_id=PIER))["blocked"]
    await db_mutations.add_inventory_item(guest, "fixture_bell_token", 1, tainted=False)
    await db_mutations.set_player_flag(guest, "fixture_bell_token.discovered", True)
    trigger = {"moments": ["quest_stage_changed"]}
    reading = {"quest_stage_exact": {"quest": CHOICE, "stage": "read_signal"}}
    async with install_events(
        authored_event("", "The rope hums.", trigger={**trigger, "condition": reading}, world_effects=[REPUTATION]),
        authored_event("", "The bell stills.", trigger={**trigger, "condition": {"quest_completed": CHOICE}}),
    ):
        with session._bind_authenticated_actor(guest, generation, lifecycle.require_authorized):
            receipt = await advance(call, CHOICE, option="raise")
    cues = [cue["description"] for cue in receipt["authored_events"]["cues"]]
    assert cues == ["The rope hums.", "The bell stills."]
    assert any("reputation +5" in note for note in session.recent_events)
    assert receipt["completed"]
    assert receipt["gate_openings"]["lines"] == [PIER_CUE, LOFT_CUE]
    assert receipt["narrative_beat"] == "The rope goes taut.\nA bell answers."
    assert await flags(pool) == {READY: "true", OPEN: "true", LOFT_OPEN: "true"}
    assert await db_quest_queries.get_player_quest(guest, WATCH) is None
    assert "gate_openings" not in await call("enter_location", location_id=PATH)
    assert session.handoff_primary(host) == guest
    scene = await call("enter_location", location_id=PATH)
    assert "gate_openings" not in scene
    assert scene["quest_offers"] == [OFFER]
    assert (await advance(call, WATCH, 0))["new_stage"] == 0


async def test_places_sharing_a_flag_the_stage_raised_each_speak_once(world):
    pool, new_session = world
    _, _, call = await new_session()
    await advance(call, stage=0)
    loft = await pool.fetchval("SELECT data FROM locations WHERE id=$1", LOFT)
    quest = await pool.fetchval("SELECT data FROM quests WHERE id=$1", RAISE)
    shared = json.loads(loft) | {"requires": {"world_flag": OPEN}}
    raised = json.loads(quest)
    raised["stages"][0]["on_complete"]["world_effects"] = [
        f"set_world_flag:{OPEN}",
        f"unlock_location:{PIER}",
        f"unlock_location:{LOFT}",
        f"unlock_location:{PIER}",
    ]
    try:
        await pool.execute("UPDATE locations SET data=$2::jsonb WHERE id=$1", LOFT, json.dumps(shared))
        await pool.execute("UPDATE quests SET data=$2::jsonb WHERE id=$1", RAISE, json.dumps(raised))
        assert (await advance(call))["gate_openings"]["lines"] == [PIER_CUE, LOFT_CUE]
    finally:
        await pool.execute("UPDATE locations SET data=$2::jsonb WHERE id=$1", LOFT, loft)
        await pool.execute("UPDATE quests SET data=$2::jsonb WHERE id=$1", RAISE, quest)


async def test_existing_offer_respects_timing_and_retirement(world):
    pool, new_session = world
    player, session, call = await new_session()
    await advance(call, stage=0)
    await advance(call)
    original = await pool.fetchval("SELECT data FROM quests WHERE id=$1", WATCH)
    authored = json.loads(original)
    authored["prerequisite"] = {"level_at_least": 20}
    try:
        await pool.execute("UPDATE quests SET data=$2::jsonb WHERE id=$1", WATCH, json.dumps(authored))
        assert "quest_offers" not in await call("enter_location", location_id=QUAY)
        with pytest.raises(ToolError, match="time for this quest"):
            await advance(call, WATCH, 0)
        authored["prerequisite"] = {"world_flag": READY}
        await pool.execute("UPDATE quests SET data=$2::jsonb WHERE id=$1", WATCH, json.dumps(authored))
        assert (await call("enter_location", location_id=QUAY))["quest_offers"] == [OFFER]
        npc = await call("query_info", kind="npc", target_id="fixture_guide")
        assert OFFER not in npc.get("quest_offers", [])
        await call("move_player", destination_id="fixture_outer_quay")
        scene = await call("enter_location", location_id=session.location_id)
        assert "quest_offers" not in scene
        assert [npc["id"] for npc in scene["npcs"] if OFFER in npc.get("quest_offers", [])] == ["fixture_lamplighter"]
        authored["retired"] = {}
        await pool.execute("UPDATE quests SET data=$2::jsonb WHERE id=$1", WATCH, json.dumps(authored))
        with pytest.raises(ToolError, match="is retired"):
            await advance(call, WATCH, 0)
        assert OFFER not in (await call("query_info", kind="npc", target_id="fixture_lamplighter")).get(
            "quest_offers", []
        )
        assert await db_quest_queries.get_player_quest(player, WATCH) is None
    finally:
        await pool.execute("UPDATE quests SET data=$2::jsonb WHERE id=$1", WATCH, original)


async def test_rollback_discards_effects_and_the_opening_claim(world, monkeypatch):
    pool, new_session = world
    player, session, call = await new_session()
    await advance(call, stage=0)
    session.location_id = PATH
    assert (await call("move_player", destination_id=PIER))["blocked"]
    before = await db_quest_queries.get_player_quest(player, RAISE)
    events = list(published_payloads(session.room))
    notes = list(session.recent_events)
    original = db_mutations.set_player_quest

    async def fail_after_effects(*args, conn, **kwargs):
        await original(*args, conn=conn, **kwargs)
        assert await flags(conn) == {READY: "true", OPEN: "true", LOFT_OPEN: "true"}
        assert await db_quest_queries.has_quest_offer(player, WATCH, conn=conn)
        assert await move_destination(conn) == LOFT
        assert not await conn.fetchval("SELECT count(*) FROM public.gate_refusals WHERE player_id=$1", player)
        assert published_payloads(session.room) == events
        raise RuntimeError("injected failure after world effects")

    async with pool.acquire() as observer:
        with monkeypatch.context() as fault:
            fault.setattr(db_mutations, "set_player_quest", fail_after_effects)
            with pytest.raises(RuntimeError, match="injected failure after world effects"):
                await advance(call)
        assert await db_quest_queries.get_player_quest(player, RAISE, conn=observer) == before
        assert await flags(observer) == {}
        assert await move_destination(observer) is None
        assert not await db_quest_queries.has_quest_offer(player, WATCH, conn=observer)
        assert await observer.fetchval("SELECT count(*) FROM public.gate_refusals WHERE player_id=$1", player) == 1
    assert published_payloads(session.room) == events
    assert list(session.recent_events) == notes
    assert (await call("move_player", destination_id=PIER))["blocked"]
    assert (await advance(call))["gate_openings"]["lines"] == [PIER_CUE, LOFT_CUE]


async def test_concurrent_finishes_both_commit_and_claim_each_players_refusal(world, monkeypatch):
    pool, new_session = world
    first, first_session, one = await new_session()
    second, second_session, two = await new_session()
    for session, call in ((first_session, one), (second_session, two)):
        await advance(call, stage=0)
        session.location_id = PATH
        assert (await call("move_player", destination_id=PIER))["blocked"]
    original = world_effects.set_world_flag
    barrier = asyncio.Barrier(2)

    async def synchronize(identity, value, **kwargs):
        if identity == READY:
            await barrier.wait()
        return await original(identity, value, **kwargs)

    monkeypatch.setattr(world_effects, "set_world_flag", synchronize)
    receipts = await asyncio.wait_for(asyncio.gather(advance(one), advance(two)), timeout=10)
    assert all(receipt["completed"] for receipt in receipts)
    assert sorted(receipt["gate_openings"]["lines"] for receipt in receipts) == sorted(
        [[PIER_CUE], [PIER_CUE, LOFT_CUE]]
    )
    assert await flags(pool) == {READY: "true", OPEN: "true", LOFT_OPEN: "true"}
    assert await move_destination(pool) == LOFT
    for player, call in ((first, one), (second, two)):
        progress = await db_quest_queries.get_player_quest(player, RAISE)
        assert progress is not None and progress["status"] == "completed"
        assert (await call("enter_location", location_id=PATH))["quest_offers"] == [OFFER]
        assert (await advance(call, WATCH, 0))["new_stage"] == 0


@pytest.mark.parametrize(
    "requirement",
    [
        {"level_at_least": 2},
        {"all": [{"world_flag": OPEN}]},
        {"any": [{"all": [{"world_flag": OPEN}]}, {"item": "fixture_bell_token"}]},
        {"any": [{"world_flag": OPEN}, {"world_flag": READY}]},
    ],
)
def test_unlock_refuses_requirements_that_do_not_name_one_independent_flag(requirement):
    rows, errors = load_tree(pack_file(""))
    assert not errors
    pier = next(row for row in rows["locations.json"] if row["id"] == PIER)
    pier["requires"] = requirement
    errors, _ = validate_rows(rows, check_assets=False)
    assert any(
        f"quests.json: {RAISE}: stages[0].on_complete.world_effects[1]:" in error
        and "exactly one direct world_flag" in error
        for error in errors
    ), errors


@pytest.mark.parametrize(
    "effect, flag, reader",
    [
        (f"set_world_flag:{READY}", READY, f"quests.json: {WATCH}: /prerequisite/world_flag"),
        (f"unlock_location:{PIER}", OPEN, f"locations.json: {PIER}: /requires/world_flag"),
    ],
)
@pytest.mark.parametrize("retire_option", [False, True])
def test_only_a_live_quest_effect_produces_its_world_flag(effect, flag, reader, retire_option):
    rows, errors = load_tree(pack_file(""))
    assert not errors
    quests = {row["id"]: row for row in rows["quests.json"]}
    quests[RAISE]["stages"][0]["on_complete"]["world_effects"].remove(effect)
    if flag == OPEN:
        quests[CHOICE]["stages"][1]["on_complete"]["world_effects"].remove(effect)
    if retire_option:
        quests[CHOICE]["retired"] = {}
    errors, _ = validate_rows(rows, check_assets=False)
    diagnostic = f"{reader}: no producer for world_flag {flag!r}"
    assert (diagnostic in errors) is retire_option, errors


async def test_an_absent_member_keeps_their_opening_cue_until_they_return(world, monkeypatch):
    _, new_session = world
    host, session, call = await new_session()
    guest, guest_session, guest_call = await new_session(PATH)
    assert (await guest_call("move_player", destination_id=PIER))["blocked"]
    lifecycle, participant = await connect_gate_party(session, host, guest, monkeypatch)
    lifecycle._on_disconnected(participant)
    await advance(call, stage=0)
    assert (await advance(call))["gate_openings"]["lines"] == [PIER_CUE, LOFT_CUE]
    scene = await guest_call("enter_location", location_id=guest_session.location_id)
    assert scene["gate_openings"]["lines"] == [PIER_CUE]
    assert "gate_openings" not in await guest_call("enter_location", location_id=guest_session.location_id)


async def test_a_guest_keeps_what_an_event_already_gave_them(world, monkeypatch):
    pool, new_session = world
    host, session, call = await new_session()
    guest, _, guest_call = await new_session()
    paid = authored_event(PATH, "Gulls scatter.", world_effects=[REPUTATION])
    start = authored_event(PATH, "A lamp gutters.", world_effects=[f"start_quest:{CHOICE}"])
    async with install_events(paid):
        await guest_call("move_player", destination_id=PATH)
        await guest_call("move_player", destination_id=QUAY)
        await advance(guest_call, CHOICE, 0)
        held = await db_quest_queries.get_player_quest(guest, CHOICE)
        await connect_gate_party(session, host, guest, monkeypatch)
        async with install_events(start):
            await call("move_player", destination_id=PATH)
    standing = await pool.fetch(
        "SELECT player_id, data->>'value' AS value FROM public.player_reputation WHERE player_id = ANY($1)",
        [host, guest],
    )
    assert {row["player_id"]: row["value"] for row in standing} == {host: "5", guest: "5"}
    assert await db_quest_queries.get_player_quest(guest, CHOICE) == held
    [packet] = [event for event in published_payloads(session.room) if event.get("quest_id") == CHOICE]
    assert set(packet["members"]) == {host}
    assert session.player_summary_metrics[host]["quest_progress"] == session.session_quests_progressed == [CHOICE]
    assert session.player_summary_metrics[guest]["quest_progress"] == []
