"""Authored event admission and settlement."""

import asyncio
import json
from collections import Counter
from contextlib import asynccontextmanager
from uuid import uuid4

import asyncpg
import pytest
from _kismet_fate_fixtures import game_tools
from acceptance._gate_party import connect_gate_party
from acceptance.combat_harness_helpers import mock_combat_agent_factory as mock_combat_agent_factory
from acceptance.first_episode_harness import episode, prepare_persisted_player, until
from acceptance.gnasher_harness import GnasherHarness
from acceptance.release_snapshot_fixtures import apply
from acceptance.release_snapshot_fixtures import authored_release as authored_release
from acceptance.seeds import seed_player
from authored_event_fixture import authored_event, install_events
from content_check import load_tree, validate_rows  # type: ignore[import-not-found]
from livekit.agents.llm import ToolError
from pack_files import pack_file
from quest_fixtures import stored_quest_progress
from sample_fixtures import make_context, make_mock_room, published_payloads

import db
import db_mutations
import db_queries
import db_quest_queries
import event_rows
import event_types as E
import movement_tools
from background_process import BackgroundProcess
from bg_speech import SpeechPriority
from movement_tools import move_player
from quest_tools import update_quest
from scene_encounter_registry_catalog import load_scene_encounters
from travel_tools import travel

REPUTATION = "fixture_tidemenders_circle_reputation completed_faction_quest"


@pytest.mark.parametrize(
    "change, field, diagnostic",
    [
        ({"world_effects": ["unknown:demo"]}, "world_effects[0]", "Unknown world effect"),
        ({"world_effects": ["start_quest:absent"]}, "world_effects[0]", "unknown quest"),
        ({"world_effects": ["set_flag:bell:+1"]}, "world_effects[0]", "Relative flag effect"),
        ({"scope": "per_world"}, "world_effects[0]", "require shared effects"),
        (
            {"trigger": {"moments": ["place_entered"], "location_id": "absent"}},
            "/trigger/location_id",
            "unknown location",
        ),
        (
            {"trigger": {"moments": ["fight_ended"], "encounter_id": "absent"}},
            "/trigger/encounter_id",
            "unknown encounter",
        ),
        (
            {
                "trigger": {
                    "moments": ["quest_stage_changed"],
                    "condition": {"quest_stage_exact": {"quest": "fixture_bell", "stage": "absent"}},
                }
            },
            "/trigger/condition/quest_stage_exact/stage",
            "unknown stage",
        ),
        (
            {"trigger": {"moments": ["place_entered"], "condition": {"player_flag": "absent"}}},
            "/trigger/condition/player_flag",
            "no producer",
        ),
        (
            {"trigger": {"moments": ["place_entered"], "condition": {"world_flag": "absent"}}},
            "/trigger/condition/world_flag",
            "no producer",
        ),
        (
            {"dm_instructions": {"mood": "quiet", "key_beats": [], "sound_effects": ["absent"]}},
            "/dm_instructions/sound_effects/0",
            "unknown sound",
        ),
    ],
)
def test_live_event_references_are_admitted(change, field, diagnostic):
    rows, errors = load_tree(pack_file(""))
    assert not errors
    bell = next(row for row in rows["events.json"] if row["id"] == "fixture_bell_event")
    bell.update(change)
    errors, _ = validate_rows(rows, check_assets=False)
    assert any(f"events.json: fixture_bell_event: {field}" in error and diagnostic in error for error in errors), errors


@pytest.mark.parametrize("route", ["walk", "travel"])
async def test_registered_arrival_fires_at_quest_transition(reset_db_pool, set_aethos_clock, rolls, route):
    set_aethos_clock(12)
    pool = await db.get_pool()
    player = await seed_player(pool, player_id=f"event_{uuid4().hex}", location_id="fixture_quay")
    try:
        sd = make_context(player, location_id="fixture_quay", room=make_mock_room()).userdata
        call = game_tools(sd, update_quest, move_player, travel)
        await call("update_quest", quest_id="fixture_bell", new_stage_id=0)
        await call("move_player", destination_id="fixture_path")
        if route == "walk":
            arrival = await call("move_player", destination_id="fixture_cave")
        else:
            with rolls({20: 20}):
                arrival = await call("travel", destination_id="fixture_cave", mode="scenic", hours=4)
        assert json.dumps(arrival).count("The bell rings once.") == 1
        assert "authored_events" not in arrival
        assert arrival["quest_updates"][0]["authored_events"]["cues"][0]["description"] == "The bell rings once."
        row = await db_queries.get_player(player)
        assert row is not None and row["flags"]["fixture_bell_heard"] is True
        assert "quest_stage_exact" not in json.dumps([arrival, published_payloads(sd.room)])
        await call("move_player", destination_id="fixture_path")
        replay = await call("move_player", destination_id="fixture_cave")
        assert "The bell rings once." not in json.dumps(replay)
    finally:
        await pool.execute("DELETE FROM public.players WHERE player_id = $1", player)


def test_held_flag_producer_is_reported_and_cannot_satisfy_another_row():
    rows, errors = load_tree(pack_file(""))
    assert not errors
    bell, fight, *_ = rows["events.json"]
    fight["trigger"]["condition"] = {"all": [{"player_flag": "fixture_bell_heard"}]}
    assert validate_rows(rows, check_assets=False)[0] == []
    bell["held"] = "Waiting for the bell keeper."
    errors, notices = validate_rows(rows, check_assets=False)
    assert any("fixture_bell_fight_event: /trigger/condition/all/0/player_flag: no producer" in e for e in errors)
    assert "events.json: fixture_bell_event: /held: Waiting for the bell keeper." in notices


@pytest.mark.parametrize("kind", ["exit", "prerequisite"])
def test_primary_only_leaf_is_rejected_outside_events(kind):
    rows, errors = load_tree(pack_file(""))
    assert not errors
    condition = {"all": [{"quest_stage_exact": {"quest": "fixture_bell", "stage": "fixture_clear_bell"}}]}
    if kind == "exit":
        path = next(row for row in rows["locations.json"] if row["id"] == "fixture_path")
        path["exits"]["down"].update(requires=condition, blocked_hint="Listen to the bell.", open_hint="The way opens.")
    else:
        next(quest for quest in rows["quests.json"] if quest["id"] == "fixture_beacon_watch")["prerequisite"] = (
            condition
        )
    errors, _ = validate_rows(rows, check_assets=False)
    assert any("quest_stage_exact requires an event condition" in error for error in errors), errors


async def test_quest_event_starts_only_present_recipients_and_never_replays_for_guest(
    reset_db_pool, set_aethos_clock, monkeypatch
):
    set_aethos_clock(12)
    pool = await db.get_pool()
    players = [await seed_player(pool, player_id=f"event_{uuid4().hex}", location_id="fixture_quay") for _ in range(2)]
    host, guest = players
    try:
        sd = make_context(host, location_id="fixture_quay", room=make_mock_room()).userdata
        await connect_gate_party(sd, host, guest, monkeypatch)
        call = game_tools(sd, update_quest, move_player)
        await call("update_quest", quest_id="fixture_bell", new_stage_id=0)
        await call("move_player", destination_id="fixture_path")
        await call("move_player", destination_id="fixture_cave")
        progress = await db_quest_queries.get_player_quest(guest, "fixture_bell")
        assert progress is not None and progress["stage_id"] == "fixture_clear_bell"
        resumed = make_context(guest, location_id="fixture_cave", room=make_mock_room()).userdata
        guest_call = game_tools(resumed, move_player)
        await guest_call("move_player", destination_id="fixture_path")
        repeat = await guest_call("move_player", destination_id="fixture_cave")
        assert "authored_events" not in repeat
        receipt = await call("update_quest", quest_id="fixture_bell", new_stage_id=2)
        assert json.dumps(receipt).count("Two faint knocks answer from the water.") == 1
        for pid in players:
            row = await db_queries.get_player(pid)
            assert row is not None and row["flags"]["fixture_bell_heard"] is True
            quest = await db_quest_queries.get_player_quest(pid, "fixture_beacon_watch")
            assert quest and quest["stage_id"] == "fixture_take_watch"
        (packet,) = [
            event
            for event in published_payloads(sd.room)
            if event["type"] == E.QUEST_UPDATED and event["quest_id"] == "fixture_beacon_watch"
        ]
        assert set(packet["members"]) == {host, guest}
        assert {
            rec["player_id"]
            for rec in await pool.fetch(
                "SELECT player_id FROM public.event_occurrences WHERE player_id = ANY($1) "
                "AND event_id = 'fixture_bell_choice_event'",
                players,
            )
        } == {host, guest}
    finally:
        await pool.execute("DELETE FROM public.players WHERE player_id = ANY($1)", players)


async def test_fight_event_is_shared_and_resolved_once_for_two_parties(reset_db_pool, monkeypatch):
    await load_scene_encounters()
    fights = [GnasherHarness(), GnasherHarness()]
    try:
        for fight in fights:
            await fight.prepare((3,), companion=None, location="fixture_cave")
            await fight.command("enter_mode", {"mode": "combat", "encounter_id": "fixture_bell_encounter"})
        first = fights[0]
        player = first.players[0]
        await db_mutations.set_player_quest(player, "fixture_bell", await stored_quest_progress("fixture_bell", 1))
        before = published_payloads(first.sd.room)
        assert first.sd.combat_state is not None
        combat_id = first.sd.combat_state.combat_id
        delete = db_mutations.delete_combat_state

        async def fail_after_settlement(combat_id, *, conn):
            await delete(combat_id, conn=conn)
            assert (
                await conn.fetchval(
                    "SELECT event_id FROM public.event_occurrences WHERE event_id = 'fixture_bell_fight_event'"
                )
                == "fixture_bell_fight_event"
            )
            raise ToolError("Injected late combat failure")

        with monkeypatch.context() as patch:
            patch.setattr(db_mutations, "delete_combat_state", fail_after_settlement)
            assert "Injected late combat failure" in await first.command("end_combat", {"outcome": "fled"}, error=True)
        assert (await first.reload()).combat_id == combat_id
        assert published_payloads(first.sd.room) == before
        assert not await first.pool.fetchval("SELECT 1 FROM public.world_flags WHERE flag_name = 'fixture_bell_echo'")
        other_fight = {"moments": ["fight_ended"], "encounter_id": "shade_cluster"}
        others = [
            authored_event("", "A shade hisses.", trigger=other_fight),
            authored_event("", "Dust falls.", trigger={"moments": ["fight_ended"]}, world_effects=[REPUTATION]),
        ]
        async with install_events(*others):
            outcomes = [await fight.command("end_combat", {"outcome": "fled"}) for fight in fights]
        assert "A shade hisses." not in json.dumps(outcomes)
        assert any("reputation +5" in note for note in first.sd.recent_events)
        handoff = first.session.current_agent.chat_ctx.messages()
        assert sum("A low echo rolls through the rock." in (item.text_content or "") for item in handoff) == 1
        assert json.dumps(outcomes[0]).count("A low echo rolls through the rock.") == 1
        row = await db_queries.get_player(player)
        assert row is not None and row["flags"]["fixture_bell_heard"] is True
        assert "A low echo rolls through the rock." not in json.dumps(outcomes[1])
        assert (
            await fights[0].pool.fetchval(
                "SELECT count(*) FROM public.event_occurrences WHERE event_id = 'fixture_bell_fight_event' AND player_id IS NULL"
            )
            == 1
        )
    finally:
        pool = await db.get_pool()
        await pool.execute("DELETE FROM public.event_occurrences WHERE event_id = 'fixture_bell_fight_event'")
        await pool.execute("DELETE FROM public.world_flags WHERE flag_name = 'fixture_bell_echo'")
        for fight in fights:
            await fight.close()


async def test_two_sessions_claim_one_arrival_for_the_same_primary(reset_db_pool, set_aethos_clock):
    set_aethos_clock(12)
    pool = await db.get_pool()
    player = await seed_player(pool, player_id=f"event_{uuid4().hex}", location_id="fixture_quay")
    try:
        sd = make_context(player, location_id="fixture_quay", room=make_mock_room()).userdata
        setup = game_tools(sd, update_quest, move_player)
        await setup("update_quest", quest_id="fixture_bell", new_stage_id=0)
        await setup("update_quest", quest_id="fixture_bell", new_stage_id=1)
        await setup("move_player", destination_id="fixture_path")
        peer = make_context(player, location_id="fixture_path", room=make_mock_room()).userdata
        calls = (setup, game_tools(peer, move_player))
        receipts = await asyncio.gather(*(call("move_player", destination_id="fixture_cave") for call in calls))
        assert json.dumps(receipts).count("The bell rings once.") == 1
        assert (
            await pool.fetchval(
                "SELECT count(*) FROM public.event_occurrences WHERE player_id = $1 AND event_id = 'fixture_bell_event'",
                player,
            )
            == 1
        )
    finally:
        await pool.execute("DELETE FROM public.players WHERE player_id = $1", player)


@pytest.mark.parametrize("failure", ["effect", "before_commit"])
async def test_authored_arrival_rolls_back_and_retries(reset_db_pool, monkeypatch, failure):
    pool = await db.get_pool()
    player = await seed_player(pool, player_id=f"event_{uuid4().hex}", location_id="fixture_path")
    event = authored_event(
        "fixture_cave",
        "A glass chime rings.",
        world_effects=["set_flag:chime_heard:true", REPUTATION],
    )
    original_write = movement_tools.write_arrival

    async def fail_after_arrival(*args, **kwargs):
        await original_write(*args, **kwargs)
        assert (
            await kwargs["conn"].fetchval(
                "SELECT data->'flags'->>'chime_heard' FROM public.players WHERE player_id = $1", player
            )
            == "true"
        )
        raise ToolError("Injected late arrival failure")

    try:
        sd = make_context(player, location_id="fixture_path", room=make_mock_room()).userdata
        call = game_tools(sd, move_player)
        bad = {**event, "world_effects": [*event["world_effects"], "unknown:injected"]}
        before = published_payloads(sd.room)
        notes_before = list(sd.recent_events)
        if failure == "effect":
            async with install_events(bad):
                with pytest.raises(ValueError, match="Unknown world effect"):
                    await call("move_player", destination_id="fixture_cave")
        else:
            async with install_events(event):
                with monkeypatch.context() as patch:
                    patch.setattr(movement_tools, "write_arrival", fail_after_arrival)
                    with pytest.raises(ToolError, match="Injected late arrival failure"):
                        await call("move_player", destination_id="fixture_cave")
                assert (
                    await pool.fetchval(
                        "SELECT count(*) FROM public.event_occurrences WHERE event_id = $1", event["id"]
                    )
                    == 0
                )
        current = await db_queries.get_player(player)
        assert current is not None
        assert current["location_id"] == sd.location_id == "fixture_path"
        assert "chime_heard" not in current.get("flags", {})
        assert published_payloads(sd.room) == before
        assert list(sd.recent_events) == notes_before
        async with install_events(event):
            receipt = await call("move_player", destination_id="fixture_cave")
            assert json.dumps(receipt).count("A glass chime rings.") == 1
            assert any("fixture_tidemenders_circle reputation +5" in note for note in sd.recent_events)
    finally:
        await pool.execute("DELETE FROM public.players WHERE player_id = $1", player)


async def test_one_arrival_takes_one_condition_snapshot_and_excludes_held_and_retired_rows(reset_db_pool):
    pool = await db.get_pool()
    player = await seed_player(pool, player_id=f"event_{uuid4().hex}", location_id="fixture_path")
    producer = authored_event(
        "fixture_cave", "A glass chime rings.", id="a_event_snapshot", world_effects=["set_flag:chime_heard:true"]
    )
    follower = authored_event(
        "fixture_cave",
        "A second chime answers.",
        id="z_event_snapshot",
        trigger={
            "moments": ["place_entered"],
            "location_id": "fixture_cave",
            "condition": {"player_flag": "chime_heard"},
        },
    )
    held = authored_event("fixture_cave", "A held cue leaks.", held="Awaiting author review.")
    retired = authored_event("fixture_cave", "A retired cue leaks.", retired={})
    try:
        sd = make_context(player, location_id="fixture_path", room=make_mock_room()).userdata
        call = game_tools(sd, move_player)
        async with install_events(producer, follower, held, retired):
            first = await call("move_player", destination_id="fixture_cave")
            assert [cue["description"] for cue in first["authored_events"]["cues"]] == [producer["description"]]
            await call("move_player", destination_id="fixture_path")
            second = await call("move_player", destination_id="fixture_cave")
            assert [cue["description"] for cue in second["authored_events"]["cues"]] == [follower["description"]]
    finally:
        await pool.execute("DELETE FROM public.players WHERE player_id = $1", player)


async def test_an_unrelated_index_adds_no_arrival_query(reset_db_pool, monkeypatch, set_aethos_clock):
    set_aethos_clock(12)
    recorded = []

    async def log_queries(conn):
        conn.add_query_logger(lambda query: recorded.append(query.query))

    async with asyncpg.create_pool(reset_db_pool, init=log_queries, min_size=2, max_size=5) as pool:
        with monkeypatch.context() as patch:
            patch.setattr(db, "_pool", pool)
            player = await seed_player(pool, player_id=f"event_{uuid4().hex}", location_id="fixture_quay")
            try:
                sd = make_context(player, location_id="fixture_quay", room=make_mock_room()).userdata
                call = game_tools(sd, move_player)
                await call("move_player", destination_id="fixture_path")
                await call("move_player", destination_id="fixture_quay")

                async def measure():
                    await asyncio.sleep(0)
                    recorded.clear()
                    result = await call("move_player", destination_id="fixture_path")
                    await asyncio.sleep(0)
                    # The scene response fans out independent reads after arrival. Compare the actual
                    # transaction calls where the evaluator runs, including both begin and commit.
                    return result, Counter(recorded[: len(recorded) - recorded[::-1].index("COMMIT;")])

                unrelated = authored_event("fixture_depths", "A pebble falls.")
                matching = authored_event("fixture_path", "A chime breaks the silence.")

                async def no_evaluator(*args, **kwargs):
                    pass

                with monkeypatch.context() as baseline:
                    baseline.setattr(movement_tools.event_triggers, "settle", no_evaluator)
                    _, empty = await measure()
                await call("move_player", destination_id="fixture_quay")
                async with install_events(unrelated):
                    unrelated_receipt, populated = await measure()
                    assert "authored_events" not in unrelated_receipt
                assert empty and populated == empty
                await call("move_player", destination_id="fixture_quay")
                async with install_events(matching):
                    matching_receipt, matched = await measure()
                    assert matching_receipt["authored_events"]["cues"][0]["description"] == matching["description"]
                assert matched.total() > populated.total()
            finally:
                await pool.execute("DELETE FROM public.players WHERE player_id = $1", player)
                await event_rows.load_event_rows()


async def test_session_entry_speaks_once_across_reconnect_and_a_new_session(
    fresh_migrated_db, authored_release, livekit_server, tmp_path, monkeypatch
):
    cue = "The bell rings once."
    second_cue = "Water patters into the hollow stone."
    competing_cue = "A shout cuts across the chamber."
    path = authored_release / "events.json"
    rows = json.loads(path.read_text())
    rows.append(authored_event("fixture_cave", second_cue))
    path.write_text(json.dumps(rows))
    await apply(fresh_migrated_db)
    queue = BackgroundProcess._queue_speech

    def compete(background, priority, instructions, **kwargs):
        queue(background, priority, instructions, **kwargs)
        if cue in instructions:
            queue(background, SpeechPriority.CRITICAL, competing_cue)

    monkeypatch.setattr(BackgroundProcess, "_queue_speech", compete)

    async def prepare(player_id: str) -> None:
        await prepare_persisted_player(player_id, location="fixture_cave", companion="fixture_rook")
        await db_mutations.set_player_quest(player_id, "fixture_bell", await stored_quest_progress("fixture_bell", 1))

    first = tmp_path / "entry"
    first.mkdir()
    async with episode(livekit_server, first, prepare=prepare, preserve=True, initial_agent="ExplorationAgent") as run:
        await until(lambda: run.instructed(cue) and run.instructed(competing_cue))
        assert run.instructed(second_cue)
        assert [text for _, text in run.speeches if second_cue in text and cue in text]
        assert sum(cue in instructions for _, instructions in run.speeches) == 1
        await run.reconnect()
        await until(lambda: run.instructed("The player reconnected after a brief drop."))
        assert sum(cue in instructions for _, instructions in run.speeches) == 1
        assert not run.instructed("quest_stage_exact")
        player = run.player_id
    second = tmp_path / "reentry"
    second.mkdir()
    async with episode(livekit_server, second, player_id=player, initial_agent="ExplorationAgent") as run:
        await until(lambda: bool(run.packets(E.SESSION_INIT)))
        assert all(cue not in instructions for _, instructions in run.speeches)


async def test_quest_transition_rolls_back_event_and_quest_start_together(reset_db_pool, monkeypatch, set_aethos_clock):
    set_aethos_clock(12)
    pool = await db.get_pool()
    player = await seed_player(pool, player_id=f"event_{uuid4().hex}", location_id="fixture_quay")
    transaction = db.transaction

    @asynccontextmanager
    async def fail_before_commit():
        async with transaction() as conn:
            yield conn
            assert await db_quest_queries.get_player_quest(player, "fixture_beacon_watch", conn=conn) is not None
            raise ToolError("Injected late quest failure")

    try:
        sd = make_context(player, location_id="fixture_quay", room=make_mock_room()).userdata
        call = game_tools(sd, update_quest, move_player)
        await call("update_quest", quest_id="fixture_bell", new_stage_id=0)
        await call("move_player", destination_id="fixture_path")
        await call("move_player", destination_id="fixture_cave")
        before = published_payloads(sd.room)
        with monkeypatch.context() as patch:
            patch.setattr(db, "transaction", fail_before_commit)
            with pytest.raises(ToolError, match="Injected late quest failure"):
                await call("update_quest", quest_id="fixture_bell", new_stage_id=2)
        assert published_payloads(sd.room) == before
        assert await db_quest_queries.get_player_quest(player, "fixture_beacon_watch") is None
        original = await db_quest_queries.get_player_quest(player, "fixture_bell")
        assert original is not None and original["stage_id"] == "fixture_clear_bell"
        assert not await pool.fetchval(
            "SELECT 1 FROM public.event_occurrences WHERE player_id = $1 AND event_id = 'fixture_bell_choice_event'",
            player,
        )
        retry = await call("update_quest", quest_id="fixture_bell", new_stage_id=2)
        assert json.dumps(retry).count("Two faint knocks answer from the water.") == 1
    finally:
        await pool.execute("DELETE FROM public.players WHERE player_id = $1", player)
