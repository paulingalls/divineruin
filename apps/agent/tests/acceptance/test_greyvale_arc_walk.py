"""Greyvale arc through the registered CLI agent tools and real reward authority."""

import asyncio
import json
import os
from pathlib import Path

import pytest
from acceptance.artifact_choice_steps import *  # noqa: F403
from acceptance.disposition_event_assertions import assert_named_disposition, listen
from acceptance.emris_reveal_steps import *  # noqa: F403
from acceptance.fragment_door_steps import *  # noqa: F403
from acceptance.greyvale_arc_walk_harness import ROAD, TOWN, ArcWalk
from acceptance.greyvale_finish_line import (
    assert_finish,
    assert_scheduled_quest_direction,
    enter_surfaced_combat,
    quest_corpus,
    refresh,
    scene_hint,
    start_warm,
)
from acceptance.journal_steps import *  # noqa: F403
from acceptance.quest_decision_walk import (
    assert_completed_decision_on_resume,
    assert_remembered,
    command,
    decision_walk,
)
from acceptance.rest_walk import *  # noqa: F403
from acceptance.ruins_fight_steps import *  # noqa: F403
from acceptance.test_creature_catalog import seed_content
from db_reset import reset_db_globals
from pack_files import scratch_pack
from pytest_bdd import given, parsers, scenarios, then, when

import db
import db_quest_queries
import db_relationship_queries
import event_types as E
from background_process import BackgroundProcess

# Pins the Greyvale quest decisions, aliases, and story prompts.
pytestmark = pytest.mark.pack_acceptance

MOBILE = Path(__file__).resolve().parents[4] / "apps/mobile"

scenarios("features/greyvale_arc_walk.feature")


@pytest.fixture(autouse=True)
def current_arc_content(harness):
    async def invalidate():
        prefix = os.environ.get("CONTENT_CACHE_PREFIX", "")
        await (await db.get_redis()).delete(prefix + "quest:greyvale_anomaly", prefix + "scene:scene_return_to_accord")

    harness.run_sync(invalidate())


@pytest.mark.parametrize("option", ["keep_artifact", "show_companion"])
def test_seeded_decision_knowledge_reaches_live_and_resumed_prompts(
    fresh_migrated_db, harness, tmp_path, monkeypatch, option
):
    config = harness.stack.enter_context(monkeypatch.context())
    pack = scratch_pack(tmp_path, config)
    quests_path = pack / "quests.json"
    quests = json.loads(quests_path.read_text())
    quest = next(row for row in quests if row["id"] == "greyvale_anomaly")
    options = quest["stages"][6]["completion_conditions"]["options"]
    sentence = f"Remember the authored account of {option}."
    options[option]["companion_knowledge"] = sentence
    quests_path.write_text(json.dumps(quests))
    config.setenv("DATABASE_URL", fresh_migrated_db)
    config.setenv("CONTENT_CACHE_PREFIX", f"pack-decision:{option}:")
    harness.run_sync(reset_db_globals())

    async def walk():
        await seed_content.main()
        arc = await decision_walk(harness)
        assert not (await command(arc, 7, option)).is_error
        await assert_remembered(arc, option, sentence)
        assert not (await command(arc, 8)).is_error
        await assert_remembered(arc, option, sentence)
        await assert_completed_decision_on_resume(arc, option, sentence)

    # The autouse arc fixture opens the harness before this test's database.
    harness.stack.callback(lambda: harness.run_sync(db.close_all()))
    with harness.stack:
        harness.run_sync(walk())


@given(parsers.parse("a road quest holder using {tool}"))
def road_holder(harness, tool):
    arc = harness.run_sync(ArcWalk().start(harness, tool))
    harness.state.update(arc=arc, disposition_bus=listen(arc.sd))


@when("they arrive in Millhaven")
def arrive(harness):
    arc = harness.state["arc"]
    harness.state["result"] = harness.run_sync(arc.arrive())


@then("the road reward and next objective reach the DM")
def reward(harness):
    arc = harness.state["arc"]
    harness.run_sync(arc.rewarded(harness.state["result"]))
    assert_named_disposition(
        BackgroundProcess(arc.session, arc.sd),
        harness.state["disposition_bus"],
        arc.events,
        npc_id="guildmaster_torin",
        npc_name="Guildmaster Torin",
        previous="neutral",
        new="friendly",
        reason="world_effect: torin_disposition +1",
    )


@then("later arrivals leave rewards and unrelated stages unchanged")
def repeats(harness):
    async def check():
        arc = harness.state["arc"]
        await arc.arrive(ROAD)
        await arc.unchanged_arrival()
        for stage, status in [(1, "active"), (None, "active"), (8, "completed")]:
            other = await ArcWalk().start(harness, arc.tool, stage, status)
            await other.unchanged_arrival()

    harness.run_sync(check())


@given("private quests with different completion conditions")
def conditions(harness):
    async def setup():
        arc = await ArcWalk().start(harness, "move_player", stage=None)
        ids = {}
        for kind in ["combat_completed", "item_discovered", "npc_interaction", "decision_made", "knowledge_acquired"]:
            ids[kind] = await arc.private_quest(harness, {"type": kind, "location": TOWN}, TOWN)
        ids["control"] = await arc.private_quest(harness, {"type": "location_reached", "location": TOWN}, ROAD)
        ids["target_only"] = await arc.private_quest(harness, {"type": "location_reached", "location": ROAD}, TOWN)
        harness.state.update(arc=arc, private=ids, before=await arc.snapshot())

    harness.run_sync(setup())


@then("only the matching location condition advances")
def matching(harness):
    async def check():
        rows, xp, disposition = await harness.state["arc"].snapshot()
        ids = harness.state["private"]
        before = {row["quest_id"]: row["data"] for row in harness.state["before"][0]}
        for row in rows:
            assert json.loads(row["data"])["stage_id"] == ("next" if row["quest_id"] == ids["control"] else "reach")
            if row["quest_id"] != ids["control"]:
                assert row["data"] == before[row["quest_id"]]
        assert xp == 50 and disposition is None
        updates = harness.state["result"]["quest_updates"]
        assert [u["quest_id"] for u in updates] == [ids["control"]]

    harness.run_sync(check())


@then("the target alone does not complete a location stage")
def target_only(harness):
    assert harness.state["private"]["target_only"] not in [
        u["quest_id"] for u in harness.state["result"]["quest_updates"]
    ]


@pytest.fixture
def mock_combat_agent_factory():
    return None


@given(parsers.parse("an active Greyvale warm session at stage {stage:d}"))
def warm_stage(harness, stage):
    harness.state["arc"] = harness.run_sync(start_warm(harness))
    harness.state["stage"] = stage


@then("its scene hint reaches the silent player")
def hint_reaches(harness):
    harness.run_sync(scene_hint(harness.state["arc"], harness.state["stage"]))


@given("a warm session walking the complete quest corpus")
def corpus_session(harness):
    harness.state["arc"] = harness.run_sync(start_warm(harness))


@then("every stage renders its finish line and the surfaced combat starts")
def finish_lines(harness):
    async def check():
        arc = harness.state["arc"]
        combat_lines = {}
        for quest in quest_corpus():
            seeded = json.loads(await arc.pool.fetchval("SELECT data FROM quests WHERE id=$1", quest["id"]))
            assert seeded == quest
            for index in range(len(quest["stages"])):
                line = await refresh(arc, quest["id"], index)
                assert_finish(line, quest, index)
                if (
                    quest["id"] == "greyvale_anomaly"
                    and quest["stages"][index]["completion_conditions"]["type"] == "combat_completed"
                ):
                    combat_lines[index] = line
        assert set(combat_lines) == {2, 4}
        for index, encounter, location in [
            (2, "hollow_patrol_greyvale", "greyvale_wilderness_north"),
            (4, "ruins_mawling_pair", "greyvale_ruins_entrance"),
        ]:
            assert encounter in combat_lines[index]
            await enter_surfaced_combat(arc, combat_lines[index], index, location)
            state = arc.sd.combat_state
            assert state is not None
            await arc.pool.execute("DELETE FROM combat_instances WHERE combat_id=$1", state.combat_id)
            arc.sd.combat_state = None
            from exploration_agent import ExplorationAgent

            arc.session.update_agent(ExplorationAgent())

    harness.run_sync(check())


@then("an unknown condition fails the warm refresh loudly")
def unknown_condition(harness):
    async def check():
        arc = harness.state["arc"]
        quest = await arc.private_quest(harness, {"type": "unwritten_condition"}, TOWN)
        with pytest.raises(ValueError, match=f"{quest}.*0.*unwritten_condition"):
            await refresh(arc, quest, 0)

    harness.run_sync(check())


@given(parsers.parse("a First Blood fight ending through {route}"))
def first_blood(harness, route):
    from unittest.mock import patch

    from acceptance._capstone_helpers import _d20
    from acceptance.first_blood_walk import FirstBloodWalk

    harness.stack.enter_context(patch("check_resolution.dice_roll", side_effect=lambda *_, **__: _d20(20)))
    arc = harness.run_sync(FirstBloodWalk().start(harness, route))
    harness.state["blood"] = arc
    harness.run_sync(arc.prepare())


@given(parsers.parse("a First Blood exclusion {case}"))
def first_blood_exclusion(harness, case):
    from acceptance.first_blood_walk import FirstBloodWalk

    options = {
        "wrong": {"encounter": "shadeling_cluster"},
        "defeat": {"outcome": "defeat"},
        "fled": {"outcome": "fled"},
        "deescalated": {"outcome": "deescalated"},
        "standing": {"cleared": False},
        "dead": {"alive": False},
        "progressed": {"stage": 3},
    }
    route = "resolve_phase" if case == "deescalated" else "end_combat"
    arc = harness.run_sync(FirstBloodWalk().start(harness, route, **options[case]))
    harness.state.update(blood=arc, blood_stage=3 if case == "progressed" else 2)
    harness.run_sync(arc.prepare())


@when("the fight ends")
def first_blood_ends(harness):
    harness.state["blood_result"] = harness.run_sync(harness.state["blood"].end())


@then("First Blood rewards and the dungeon objective reach the DM once")
def first_blood_reward(harness):
    async def check():
        arc = harness.state["blood"]
        await arc.rewarded(harness.state["blood_result"])
        await arc.replay_refused()
        await arc.fresh_encounter()

    harness.run_sync(check())


@then("First Blood stays unpaid")
def first_blood_unpaid(harness):
    async def check():
        import event_types as E

        arc = harness.state["blood"]
        marker = await db_quest_queries.get_player_quest(arc.player, "greyvale_anomaly")
        assert marker is not None and len(marker["completed_stages"]) == harness.state["blood_stage"]
        assert not [e for e in arc.events if e["type"] in {E.QUEST_UPDATED, E.WORLD_EVENT}]
        assert not [e for e in arc.events if e["type"] == E.XP_AWARDED and "Quest" in e["reason"]]
        assert await db_relationship_queries.get_npc_disposition("elder_yanna", arc.player) is None

    harness.run_sync(check())


@given(parsers.parse("a walker at {source}"))
def walker(harness, source):
    async def setup():
        arc = await ArcWalk().start(harness, "move_player", stage=None)
        await arc.pool.execute(
            "UPDATE players SET data=data || $2::jsonb WHERE player_id=$1",
            arc.player,
            json.dumps({"location_id": source}),
        )
        arc.sd.location_id = source
        harness.state["arc"] = arc

    harness.run_sync(setup())


@when(parsers.parse("they take {outbound} to {destination}"))
def walk_outbound(harness, outbound, destination):
    async def walk():
        import db

        arc = harness.state["arc"]
        source = arc.sd.location_id
        redis = await db.get_redis()
        await redis.delete(f"location:{source}", f"location:{destination}")
        result = await arc.arrive(destination)
        await assert_walk_arrival(arc, result, source, destination)
        harness.state["result"] = result

    harness.run_sync(walk())


async def assert_walk_arrival(arc, result, source, destination):
    import db_queries

    assert result["moved"]
    assert result["previous_location"] == source
    assert result["location"]["id"] == arc.sd.location_id == destination
    player = await db_queries.get_player(arc.player)
    assert player is not None and player["location_id"] == destination


@then(parsers.parse("{return_key} returns them to {source} with {outbound} leading to {destination}"))
def walk_return(harness, return_key, source, outbound, destination):
    async def walk():
        arc = harness.state["arc"]
        assert harness.state["result"]["location"]["exits"][return_key]["destination"] == source
        result = await arc.arrive(source)
        await assert_walk_arrival(arc, result, destination, source)
        assert result["location"]["exits"][outbound]["destination"] == destination

    harness.run_sync(walk())


@pytest.mark.parametrize("tool", ["move_player", "travel"])
def test_arrival_uses_seeded_corruption_and_map_positions(harness, tool):
    async def check():
        import db
        from participant_lifecycle import _publish_player_snapshot

        arc = await ArcWalk().start(harness, tool)
        original = await arc.pool.fetchval("SELECT data FROM locations WHERE id = $1", TOWN)
        town = json.loads(original)
        position = {**town["map_position"], "x": 711, "y": 622}
        redis = await db.get_redis()
        prefix = os.environ.get("CONTENT_CACHE_PREFIX", "")
        cache_keys = (prefix + "location:" + TOWN, prefix + "locations:all")
        await arc.pool.execute(
            "UPDATE locations SET data = data || $2::jsonb WHERE id = $1",
            TOWN,
            json.dumps({"corruption_level": 2, "map_position": position}),
        )
        await redis.delete(*cache_keys)
        try:
            assert arc.sd.room is not None
            await _publish_player_snapshot(arc.sd.room, arc.sd, arc.player)
            initial = next(packet for packet in arc.events if packet["type"] == E.SESSION_INIT)
            arrival_position = {**position, "x": 713}
            await arc.pool.execute(
                "UPDATE locations SET data = jsonb_set(data, '{map_position}', $2::jsonb) WHERE id = $1",
                TOWN,
                json.dumps(arrival_position),
            )
            await redis.delete(*cache_keys)
            result = await arc.arrive()
            assert arc.sd.corruption_level == 2
            if tool == "move_player":
                assert result["location"]["corruption_level"] == 2
            [arrived] = [packet for packet in arc.events if packet["type"] == E.LOCATION_CHANGED]
            for packet, expected in ((initial, position), (arrived, arrival_position)):
                assert next(row for row in packet["map_locations"] if row["location_id"] == TOWN) == {
                    "location_id": TOWN,
                    **expected,
                }
                packet_size = len(json.dumps(packet).encode())
                base_size = len(json.dumps({k: v for k, v in packet.items() if k != "map_locations"}).encode())
                print(f"{packet['type']}: {packet_size} bytes, {base_size} without map_locations")
            await arc.arrive(ROAD)
            assert arc.sd.corruption_level == 0
            assert [
                (packet["location_id"], packet["previous"], packet["level"])
                for packet in arc.events
                if packet["type"] == E.HOLLOW_CORRUPTION_CHANGED
            ] == [(TOWN, 0, 2), (ROAD, 2, 0)]
            quest_update = next(packet for packet in arc.events if packet["type"] == E.QUEST_UPDATED)
            assert arc.events.index(arrived) < arc.events.index(quest_update)
            await assert_mobile_map_consumes_packets(initial, arrived, quest_update)
        finally:
            await arc.pool.execute("UPDATE locations SET data = $2::jsonb WHERE id = $1", TOWN, original)
            await redis.delete(*cache_keys)

    harness.run_sync(check())


def test_road_quest_resolves_reassigned_npc_alias(harness):
    async def check():
        from npcs import load_npcs

        arc = await ArcWalk().start(harness, "move_player")
        bus = listen(arc.sd)
        replacement = "temple_warden_selene"
        originals = await arc.pool.fetch(
            "SELECT id, data FROM npcs WHERE id = ANY($1::text[])", ["guildmaster_torin", replacement]
        )
        await arc.pool.execute("UPDATE npcs SET data = data - 'effect_shorthand' WHERE id = 'guildmaster_torin'")
        await arc.pool.execute(
            """UPDATE npcs SET data = data || '{"effect_shorthand":"torin"}'::jsonb WHERE id = $1""",
            replacement,
        )
        try:
            await load_npcs()
            before = await db_relationship_queries.get_npc_disposition("guildmaster_torin", arc.player)
            await arc.arrive()
            assert await db_relationship_queries.get_npc_disposition("guildmaster_torin", arc.player) == before
            assert await db_relationship_queries.get_npc_disposition(replacement, arc.player) == "friendly"
            assert_named_disposition(
                BackgroundProcess(arc.session, arc.sd),
                bus,
                arc.events,
                npc_id=replacement,
                npc_name="Warden Selene",
                previous="neutral",
                new="friendly",
                reason="world_effect: torin_disposition +1",
            )
        finally:
            await arc.pool.executemany(
                "UPDATE npcs SET data = $2::jsonb WHERE id = $1",
                [(row["id"], row["data"]) for row in originals],
            )
            await load_npcs()

    harness.run_sync(check())


async def assert_mobile_map_consumes_packets(initial: dict, arrived: dict, quest_update: dict) -> None:
    process = await asyncio.create_subprocess_exec(
        "bun",
        "test",
        "./src/__tests__/use-game-events.panel.test.ts",
        "--test-name-pattern",
        "seeded map packets",
        cwd=MOBILE,
        env={**os.environ, "DATA_CHANNEL_MAP_PACKETS": json.dumps([initial, arrived, quest_update])},
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    output, _ = await process.communicate()
    assert process.returncode == 0, output.decode()


def test_emris_objective_follows_schedule(harness, set_aethos_clock):
    arc = harness.run_sync(start_warm(harness))
    harness.run_sync(assert_scheduled_quest_direction(harness, arc, set_aethos_clock))
