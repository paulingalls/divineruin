# proof-family: world
"""Drive authored gates through registered exploration tools and real stored facts."""

import asyncio
import json
from pathlib import Path
from unittest.mock import AsyncMock
from uuid import uuid4

import asyncpg
import pytest
from _kismet_fate_fixtures import game_tools
from acceptance._gate_party import connect_gate_party
from acceptance._seed_snapshot import local_release as local_release
from acceptance.release_rollback_cli import rollback
from acceptance.release_snapshot_fixtures import apply, replace_row
from acceptance.release_snapshot_fixtures import authored_release as authored_release
from acceptance.seeds import seed_player
from authored_event_fixture import authored_event, install_events
from content_check import load_tree, validate_rows  # type: ignore[import-not-found]
from content_release import digest  # type: ignore[import-not-found]
from pack_files import pack_file
from sample_fixtures import make_context, make_mock_room, published_payloads

import db
import db_content_queries
import db_exit_queries
import db_mutations
import db_queries
import event_types as E
from db_mutations_reputation import adjust_player_faction_reputation
from hollowed_hallucinations import HallucinationSelections
from movement_tools import move_player
from query_tools import query_info
from scene_tools import enter_location
from session_hydration import admit_player_places
from travel_tools import travel
from warm_layer import gather_warm_layer
from world_flags import set_world_flag

QUAY = "fixture_quay"
ROAD = "fixture_road"
WOOD = "fixture_wood"
FLAG = "companion_met"
ITEM = "fixture_bell_token"
QUEST = "fixture_bell"
STAGE = "fixture_clear_bell"
FACTION = "fixture_tidemenders_circle"
WORLD = "harbor_access"
CLOSED = "The watchman's bell rings twice. The road stays shut."
OPEN = "The watchman's bell rings once. The way is clear."


@pytest.fixture
async def world(reset_db_pool, local_release, monkeypatch):
    monkeypatch.setenv("CONTENT_CACHE_PREFIX", f"gate-{uuid4().hex}:")
    player = f"walker_{uuid4().hex}"
    pool = await db.get_pool()
    await seed_player(pool, player_id=player, location_id=QUAY)
    context = make_context(player, location_id=QUAY, room=make_mock_room())
    tools = game_tools(context.userdata, move_player, travel, enter_location, query_info)
    yield pool, player, context.userdata, tools
    await (await db.get_pool()).execute("DELETE FROM public.players WHERE player_id = $1", player)


async def gate(pool, location_id, requires, *, direction=None, schema="public", **hints):
    original = json.loads(await pool.fetchval("SELECT data FROM locations WHERE id=$1", location_id))
    row = json.loads(json.dumps(original))
    target = row if direction is None else row["exits"][direction]
    target.update({"requires": requires, "blocked_hint": CLOSED, "open_hint": OPEN, **hints})
    await pool.execute(f'UPDATE "{schema}".locations SET data=$2::jsonb WHERE id=$1', location_id, json.dumps(row))
    return original


async def restore(pool, row, *, schema="public"):
    await pool.execute(f'UPDATE "{schema}".locations SET data=$2::jsonb WHERE id=$1', row["id"], json.dumps(row))


@pytest.mark.parametrize(
    "requirement, facts",
    [
        ({"player_flag": FLAG}, "flag"),
        ({"item": ITEM}, "item"),
        ({"level_at_least": 3}, "level"),
        ({"quest_stage": {"quest": QUEST, "stage": STAGE}}, "earlier"),
        ({"quest_stage": {"quest": QUEST, "stage": STAGE}}, "later"),
        ({"quest_stage": {"quest": QUEST, "stage": STAGE}}, "completed_stage"),
        ({"quest_completed": QUEST}, "completed"),
        ({"faction_tier": {"faction": FACTION, "tier": "friendly"}}, "reputation"),
        ({"world_flag": WORLD}, "world"),
        ({"beat": WORLD}, "beat"),
    ],
)
async def test_entry_leaves_refuse_until_the_stored_fact_matches(world, requirement, facts):
    pool, player, session, call = world
    original = await gate(pool, ROAD, requirement)
    try:
        if facts in {"earlier", "later", "completed_stage", "completed"}:
            await db_mutations.set_player_quest(
                player, QUEST, {"stage_id": "fixture_find_bell", "completed_stages": []}
            )
        if facts == "flag":
            await db_mutations.set_player_flag(player, FLAG, False)
        if facts == "reputation":
            await adjust_player_faction_reputation(player, FACTION, 4, "gate setup")
        if facts in {"world", "beat"}:
            await set_world_flag(WORLD, False, conn=pool, beat=facts == "beat")
            await set_world_flag(WORLD, True, conn=pool, beat=facts != "beat")

        assert await call("move_player", destination_id=ROAD) == {
            "blocked": True,
            "destination": ROAD,
            "message": CLOSED,
        }
        assert session.location_id == QUAY
        assert not [e for e in published_payloads(session.room) if e["type"] == E.LOCATION_CHANGED]
        match facts:
            case "flag":
                await db_mutations.set_player_flag(player, FLAG, True)
            case "item":
                await db_mutations.add_inventory_item(player, ITEM, 1, tainted=False)
            case "level":
                await pool.execute("UPDATE players SET data = data || '{\"level\": 3}' WHERE player_id=$1", player)
            case "earlier" | "later":
                stage = STAGE if facts == "earlier" else "fixture_choose_bell"
                await db_mutations.set_player_quest(
                    player, QUEST, {"stage_id": stage, "completed_stages": ["fixture_find_bell"]}
                )
            case "completed" | "completed_stage":
                await db_mutations.set_player_quest(player, QUEST, {"status": "completed", "completed_stages": []})
            case "reputation":
                await adjust_player_faction_reputation(player, FACTION, 1, "gate threshold")
            case "world" | "beat":
                await set_world_flag(WORLD, True, conn=pool, beat=facts == "beat")
        receipt = await call("move_player", destination_id=ROAD)
        assert receipt["moved"] and receipt["location"]["id"] == ROAD
        assert "requires" not in json.dumps(receipt)
        assert OPEN in receipt["gate_openings"]["lines"]
    finally:
        await restore(pool, original)
        await pool.execute("DELETE FROM world_flags WHERE flag_name IN ($1, $2)", WORLD, f"beat:{WORLD}")
        await pool.execute("DELETE FROM player_quests WHERE player_id=$1", player)
        await pool.execute("DELETE FROM player_reputation WHERE player_id=$1", player)


async def test_travel_refuses_before_writes_then_next_scene_announces_once(world):
    pool, player, session, call = world
    original = await gate(pool, ROAD, {"player_flag": FLAG})
    try:
        before = await db_queries.get_player(player)
        for _ in range(2):
            receipt = await call("travel", destination_id=ROAD, mode="dangerous", hours=12, forced_march=True)
            assert receipt == {"blocked": True, "destination": ROAD, "message": CLOSED}
        assert before == await db_queries.get_player(player)
        assert session.location_id == QUAY
        assert not published_payloads(session.room)

        await db_mutations.set_player_flag(player, FLAG, True)
        assert "gate_openings" not in await call("enter_location", location_id=ROAD)
        receipt = await call("travel", destination_id=ROAD, mode="compressed")
        assert receipt["arrived"] and "gate_openings" not in receipt
        new_session = make_context(player, location_id=ROAD, room=make_mock_room()).userdata
        describe = game_tools(new_session, enter_location)
        a, b = await asyncio.gather(
            describe("enter_location", location_id=ROAD), describe("enter_location", location_id=ROAD)
        )
        assert [r["gate_openings"]["lines"] for r in (a, b) if "gate_openings" in r] == [[OPEN]]
        assert "gate_openings" not in await describe("enter_location", location_id=ROAD)
    finally:
        await restore(pool, original)


async def test_second_hop_place_gate_controls_media_and_current_directions(world):
    _, player, session, call = world
    await db.close_all()
    release = await db.pin_content_release()
    assert release is not None
    snapshot = f"content_r{release}"
    pinned_pool = await db.get_pool()
    bed = "tavern_busy"
    old_pinned = await gate(
        pinned_pool, WOOD, {"player_flag": FLAG}, schema=snapshot, ambient_sounds=bed, ambient_sounds_night=bed
    )
    try:
        catalog = await db_content_queries.get_all_locations()
        remote = await call("query_info", kind="location", target_id=WOOD)
        assert remote["id"] == WOOD and not {"requires", "blocked_hint", "open_hint"} & remote.keys()
        media = await db_exit_queries.load_media_prefetch(QUAY, catalog, (player,))
        assert WOOD not in media
        assert bed not in media
        arrival = await call("move_player", destination_id=ROAD)
        assert arrival["location"]["exits"]["east"]["obstruction"] == CLOSED
        warm = await gather_warm_layer(session, player, object(), HallucinationSelections())
        assert warm is not None
        warm = warm.text
        assert f"east (locked: {CLOSED})" in warm
        assert await call("move_player", destination_id=WOOD) == {
            "blocked": True,
            "destination": WOOD,
            "message": CLOSED,
        }
        await db_mutations.set_player_flag(player, FLAG, True)
        assert bed in await db_exit_queries.load_media_prefetch(QUAY, catalog, (player,))
        warm = await gather_warm_layer(session, player, object(), HallucinationSelections())
        assert warm is not None
        warm = warm.text
        assert f"east → {WOOD}" in warm and OPEN not in warm
        receipt = await call("move_player", destination_id=WOOD)
        assert receipt["gate_openings"]["lines"] == [OPEN]
    finally:
        await restore(pinned_pool, old_pinned, schema=snapshot)


async def test_both_gates_must_open_before_either_opening_is_described(world, monkeypatch):
    pool, player, session, call = world
    location = await gate(pool, ROAD, {"player_flag": FLAG})
    door = "A beam still braces the door."
    unbarred = "The beam lifts with a scrape."
    origin = await gate(pool, QUAY, {"item": ITEM}, direction="road", blocked_hint=door, open_hint=unbarred)
    smithy = "fixture_smithy"
    smithy_open = "The forge bell rings. The smithy opens."
    inn = "fixture_inn"
    await gate(pool, QUAY, {"player_flag": "test_bridge_pass"}, direction="west", open_hint=smithy_open)
    inn_row = await gate(pool, inn, {"level_at_least": 1}, direction="west", open_hint="The inn door swings wide.")
    try:
        assert (await call("move_player", destination_id=smithy))["message"] == CLOSED
        assert (await call("move_player", destination_id=ROAD))["message"] == CLOSED
        arrived = await call("move_player", destination_id=inn)
        assert arrived["location"]["id"] == inn and "gate_openings" not in arrived
        assert "gate_openings" not in await call("enter_location", location_id=inn)
        assert (await call("move_player", destination_id=QUAY))["location"]["id"] == QUAY

        await db_mutations.set_player_flag(player, FLAG, True)
        assert (await call("move_player", destination_id=ROAD))["message"] == door
        assert "gate_openings" not in await call("enter_location", location_id=QUAY)

        await db_mutations.add_inventory_item(player, ITEM, 1, tainted=False)
        warm = await gather_warm_layer(session, player, object(), HallucinationSelections())
        assert warm is not None
        warm = warm.text
        assert f"road → {ROAD}" in warm
        assert OPEN not in warm and unbarred not in warm

        with monkeypatch.context() as failure:
            failure.setattr("scene_tools.describe_absences", AsyncMock(side_effect=RuntimeError("scene unavailable")))
            with pytest.raises(RuntimeError, match="scene unavailable"):
                await call("enter_location", location_id=QUAY)
        scene = await call("enter_location", location_id=QUAY)
        assert set(scene["gate_openings"]["lines"]) == {OPEN, unbarred}
        assert scene["location"]["exits"]["road"] == {"destination": ROAD}
        assert "gate_openings" not in await call("enter_location", location_id=QUAY)
        await pool.execute(
            "UPDATE players SET data = jsonb_set(data, '{divine_favor}', $2::jsonb) WHERE player_id = $1",
            player,
            json.dumps({"patron": "none", "level": 0, "max": 100}),
        )
        location_read = await call("query_info", kind="location", target_id=QUAY)
        assert location_read["exits"]["west"]["obstruction"] == CLOSED
        await db_mutations.set_player_flag(player, "test_bridge_pass", True)
        location_read = await call("query_info", kind="location", target_id=QUAY)
        assert location_read["gate_openings"]["lines"] == [smithy_open]
        assert "obstruction" not in location_read["exits"]["west"]
        assert session.location_id == QUAY
    finally:
        await restore(pool, inn_row)
        await restore(pool, origin)
        await restore(pool, location)


async def test_nested_leaves_need_present_holders_and_refusals_follow_each_player(world, monkeypatch):
    pool, host, session, call = world
    guest = await seed_player(pool, player_id=f"guest_{uuid4().hex}", location_id=QUAY)
    origin = await gate(
        pool, QUAY, {"all": [{"player_flag": FLAG}, {"any": [{"item": ITEM}, {"level_at_least": 3}]}]}, direction="road"
    )
    lifecycle, participant = await connect_gate_party(session, host, guest, monkeypatch)
    cave = "fixture_cave"
    cave_row = await gate(pool, cave, {"item": ITEM})
    try:
        await db_mutations.set_player_flag(host, FLAG, True)

        assert (await call("move_player", destination_id=ROAD))["message"] == CLOSED
        await db_mutations.add_inventory_item(guest, ITEM, 1, tainted=False)
        lifecycle._on_disconnected(participant)
        assert await call("travel", destination_id=cave, mode="compressed") == {
            "blocked": True,
            "destination": cave,
            "message": CLOSED,
        }
        assert (await call("move_player", destination_id=ROAD))["message"] == CLOSED
        lifecycle._on_connected(participant)
        assert await lifecycle.authorize(guest) is not None
        crossed = await call("move_player", destination_id=ROAD)
        assert crossed["location"]["id"] == ROAD and crossed["gate_openings"]["lines"] == [OPEN]
        assert (await call("move_player", destination_id=QUAY))["location"]["id"] == QUAY

        await db_mutations.remove_inventory_item(guest, ITEM)
        assert (await call("move_player", destination_id=ROAD))["message"] == CLOSED
        await db_mutations.add_inventory_item(guest, ITEM, 1, tainted=False)
        lifecycle._on_disconnected(participant)
        await db_mutations.add_inventory_item(host, ITEM, 1, tainted=False)
        cue = "The watch bell rattles in the wind."
        event = authored_event(ROAD, cue, world_effects=["set_flag:watch_bell:true"])
        async with install_events(event):
            host_receipt = await call("move_player", destination_id=ROAD)
            assert host_receipt["gate_openings"]["lines"] == [OPEN]
            assert json.dumps(host_receipt).count(cue) == 1

            guest_row = await db_queries.get_player(guest)
            assert guest_row is not None and "watch_bell" not in guest_row.get("flags", {})
            await db_mutations.set_player_flag(guest, FLAG, True)
            solo = make_context(guest, location_id=QUAY, room=make_mock_room()).userdata
            guest_call = game_tools(solo, enter_location, move_player)
            assert (await guest_call("enter_location", location_id=QUAY))["gate_openings"]["lines"] == [OPEN]
            assert "gate_openings" not in await guest_call("enter_location", location_id=QUAY)
            guest_receipt = await guest_call("move_player", destination_id=ROAD)
            assert json.dumps(guest_receipt).count(cue) == 1
    finally:
        await lifecycle.aclose()
        await restore(pool, origin)
        await restore(pool, cave_row)
        await pool.execute("DELETE FROM players WHERE player_id=$1", guest)


@pytest.mark.parametrize(
    "leaf, field, diagnostic",
    [
        ({"moon": "full"}, "/moon", "unknown property"),
        ({"item": "absent_item"}, "/item", "unknown item 'absent_item'"),
        ({"quest_completed": "absent_quest"}, "/quest_completed", "unknown quest 'absent_quest'"),
        ({"quest_stage": {"quest": QUEST, "stage": "fixture_take_watch"}}, "/quest_stage/stage", "unknown stage"),
        (
            {"faction_tier": {"faction": "absent_faction", "tier": "friendly"}},
            "/faction_tier/faction",
            "unknown faction",
        ),
        ({"faction_tier": {"faction": FACTION, "tier": "absent_tier"}}, "/faction_tier/tier", "unknown tier"),
        ({"player_flag": "phantom"}, "/player_flag", "no producer for player flag 'phantom'"),
        ({"world_flag": FLAG}, "/world_flag", "no producer for world_flag"),
        ({"beat": FLAG}, "/beat", "no producer for beat"),
        ({"all": []}, "/all", "should be non-empty"),
    ],
)
def test_content_check_names_the_bad_nested_leaf(leaf, field, diagnostic):
    rows, errors = load_tree(pack_file(""))
    assert not errors
    road = next(row for row in rows["locations.json"] if row["id"] == ROAD)
    road.update(requires={"any": [{"item": ITEM}, leaf]}, blocked_hint=CLOSED, open_hint=OPEN)
    errors, _ = validate_rows(rows, check_assets=False)
    assert any(f"locations.json: {ROAD}: /requires/any/1{field}" in error and diagnostic in error for error in errors)


@pytest.mark.parametrize(
    "updates, diagnostic",
    [
        (
            {"requires": {"any": [{"item": ITEM}, {"item": "absent_item"}]}, "blocked_hint": CLOSED, "open_hint": OPEN},
            "/exits/road/requires/any/1/item: unknown item 'absent_item'",
        ),
        (
            {"requires": {"level_at_least": 3}, "open_hint": OPEN},
            "/exits/road: 'blocked_hint' is a dependency of 'requires'",
        ),
    ],
    ids=["unknown-item", "missing-blocked-hint"],
)
def test_content_check_admits_exit_gates_only_with_known_leaves_and_a_blocked_hint(updates, diagnostic):
    rows, errors = load_tree(pack_file(""))
    assert not errors
    quay = next(row for row in rows["locations.json"] if row["id"] == QUAY)
    quay["exits"]["road"].update(updates)
    errors, _ = validate_rows(rows, check_assets=False)
    assert any(f"locations.json: {QUAY}:" in error and diagnostic in error for error in errors), errors


@pytest.mark.parametrize(
    "value, retired, produced", [("true", False, True), ("false", False, False), ("true", True, False)]
)
def test_only_a_live_true_writer_produces_a_player_flag(value, retired, produced):
    rows, errors = load_tree(pack_file(""))
    assert not errors
    road = next(row for row in rows["locations.json"] if row["id"] == ROAD)
    road.update(requires={"player_flag": "bell_answered"}, blocked_hint=CLOSED, open_hint=OPEN)
    quest = next(row for row in rows["quests.json"] if row["id"] == QUEST)
    complete = quest["stages"][0].setdefault("on_complete", {})
    complete["world_effects"] = [*complete.get("world_effects", []), f"set_flag:bell_answered:{value}"]
    if retired:
        quest["retired"] = {}
    errors, _ = validate_rows(rows, check_assets=False)
    assert not any("quests.json" in error for error in errors)
    refusal = f"locations.json: {ROAD}: /requires/player_flag: no producer for player flag 'bell_answered'"
    assert (refusal not in errors) is produced


@pytest.mark.parametrize("hint", ["blocked_hint", "open_hint"])
@pytest.mark.parametrize("missing", [False, True])
def test_content_check_requires_both_lines(hint, missing):
    rows, errors = load_tree(pack_file(""))
    assert not errors
    road = next(row for row in rows["locations.json"] if row["id"] == ROAD)
    road.update(requires={"level_at_least": 3}, blocked_hint=CLOSED, open_hint=OPEN)
    if missing:
        del road[hint]
    else:
        road[hint] = "   "
    errors, _ = validate_rows(rows, check_assets=False)
    assert any(f"locations.json: {ROAD}:" in error and hint in error for error in errors)


async def test_closed_gate_allows_session_place_admission_and_outbound_movement(world):
    pool, player, _, call = world
    original = await gate(pool, ROAD, {"player_flag": FLAG})
    try:
        assert (await call("move_player", destination_id=ROAD))["message"] == CLOSED
        await db_mutations.update_player_location(player, ROAD)
        saved = await db_queries.get_player(player)
        assert saved is not None
        admitted, notice = await admit_player_places(player, saved)
        assert admitted["location_id"] == ROAD and not notice
        resumed = make_context(player, location_id=ROAD, room=make_mock_room()).userdata
        call = game_tools(resumed, enter_location, move_player)
        scene = await call("enter_location", location_id=ROAD)
        assert scene["location"]["id"] == ROAD and "gate_openings" not in scene
        assert (await call("move_player", destination_id=QUAY))["location"]["id"] == QUAY
    finally:
        await restore(pool, original)


async def test_legacy_release_is_refused_during_session_admission_and_rollback(
    authored_release: Path, fresh_migrated_db: str, tmp_path: Path
):
    exits = next(
        row["exits"] for row in json.loads((authored_release / "locations.json").read_text()) if row["id"] == QUAY
    )
    exits["road"].update(requires={"player_flag": FLAG}, blocked_hint=CLOSED, open_hint=OPEN)
    replace_row(authored_release, "locations", QUAY, exits=exits)
    legacy = await apply(fresh_migrated_db)
    assert await db.pin_content_release() == legacy
    connection = await asyncpg.connect(fresh_migrated_db)
    try:
        # Release receipts are hash-checked before rollback reaches content admission.
        catalogs = json.loads(await connection.fetchval("SELECT catalogs FROM content_releases WHERE id=$1", legacy))
        quay = next(row for row in catalogs["locations.json"] if row["id"] == QUAY)
        quay["exits"]["road"] = {"destination": ROAD, "requires": "companion_met || item:fixture_bell_token"}
        await connection.execute(
            "UPDATE content_releases SET catalogs=$2, hash=$3 WHERE id=$1",
            legacy,
            json.dumps(catalogs),
            digest(catalogs),
        )
        await connection.execute(
            f'UPDATE "content_r{legacy}".locations SET data=$2 WHERE id=$1', QUAY, json.dumps(quay)
        )
        player = {"location_id": ROAD}
        for cached in (False, True):
            if cached:
                catalog = {row["id"]: row for row in catalogs["locations.json"]}
                await db._cache_set("locations:all", json.dumps(catalog))
            with pytest.raises(ValueError, match=r"fixture_quay.*?/exits/road/requires"):
                await admit_player_places("elsewhere", player)

        current = await apply(fresh_migrated_db)
        output = tmp_path / "legacy-rollback.json"
        rejected = rollback(legacy, output)
        assert rejected.returncode == 1 and "fixture_quay" in rejected.stderr
        assert "/exits/road/requires" in rejected.stderr
        assert not output.exists()
        assert await connection.fetchval("SELECT max(id) FROM content_releases") == current
    finally:
        await connection.close()
