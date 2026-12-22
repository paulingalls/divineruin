import importlib
import json
import os
from copy import deepcopy
from pathlib import Path
from typing import cast
from unittest.mock import MagicMock
from uuid import uuid4

import asyncpg
import pytest
from acceptance.greyvale_arc_walk_harness import ArcWalk
from acceptance.migration_fixtures import run_migration
from acceptance.quest_decision_walk import command
from pack_files import pack_file, scratch_pack

import db
import db_mutations
import db_queries
import db_quest_queries
import event_types as E
from attribute_increase_events import publish_snapshots
from mentor_requirements import check_quest_completed
from participant_lifecycle import _setup_party_join
from session_startup import GameplayInputOwner
from warm_prompts import build_warm_layer

QUEST = "fixture_lamp_rounds"
QUAY = "fixture_quay"


MIGRATION = "108_quest_stage_identity.sql"


@pytest.fixture
def quest_walk(harness, monkeypatch):
    monkeypatch.setenv("CONTENT_CACHE_PREFIX", f"quest-edit-{uuid4().hex}:")
    arc = harness.run_sync(
        ArcWalk().start(harness, "move_player", stage=None, origin=QUAY, destination=QUAY, quest=QUEST)
    )
    room = cast(MagicMock, arc.sd.room)
    room.local_participant.publish_data.side_effect = lambda raw, **kwargs: arc.events.append(json.loads(raw))

    async def load():
        return await arc.pool.fetchval("SELECT data FROM quests WHERE id=$1", QUEST)

    original = harness.run_sync(load())

    async def cleanup():
        await arc.pool.execute("UPDATE quests SET data=$2::jsonb WHERE id=$1", QUEST, original)
        await arc.pool.execute("DELETE FROM players WHERE player_id=$1", arc.player)

    harness.stack.callback(lambda: harness.run_sync(cleanup()))
    return arc


async def step(arc, index):
    receipt = await command(arc, index)
    assert not receipt.is_error, receipt.output
    return json.loads(receipt.output)


async def reseed() -> None:
    try:
        await importlib.import_module("seed_content").main()
    except SystemExit as error:
        raise AssertionError("Quest reseed failed") from error


async def edited_quest(arc, stages, *, scenes=()):
    image = json.loads(await arc.pool.fetchval("SELECT data FROM quests WHERE id=$1", QUEST))
    image["stages"] = stages
    image["scene_graph"] = list(scenes)
    await arc.pool.execute("UPDATE quests SET data=$2::jsonb WHERE id=$1", QUEST, json.dumps(image))
    redis = await db.get_redis()
    await redis.delete(f"{os.environ['CONTENT_CACHE_PREFIX']}quest:{QUEST}")


@pytest.mark.parametrize("edit", ["reorder", "remove", "insert"])
def test_reseed_retains_live_stage(harness, quest_walk, tmp_path, monkeypatch, edit):
    arc = quest_walk
    pack = scratch_pack(tmp_path, monkeypatch)
    monkeypatch.setenv("SEED_PRODUCTION", "1")
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[4] / "scripts"))
    fixtures = pack / "players.json"
    fixture_rows = json.loads(fixtures.read_text())
    for row in fixture_rows:
        row["player_id"] += "_unseeded"
    fixtures.write_text(json.dumps(fixture_rows))
    path = pack / "quests.json"
    quests = json.loads(path.read_text())
    quest = next(row for row in quests if row["id"] == QUEST)
    first, current, following, *rest = quest["stages"]
    quest["scene_graph"] = [
        {"scene_id": "fixture_lookout_scene", "stage_refs": [1]},
        {"scene_id": "fixture_bell_scene", "stage_refs": [2]},
    ]
    current["objective"] = "Check the quay lamp."
    current["completion_conditions"] = {"type": "npc_interaction", "npc": "fixture_guide", "topic": "lamps"}
    following["objective"] = "Listen for the bell."
    first["on_complete"]["xp"] = 50
    path.write_text(json.dumps(quests))

    async def walk():
        await reseed()
        await step(arc, 0)
        await step(arc, 1)
        player = await db_queries.get_player(arc.player)
        assert player is not None and player["xp"] == 50
        if edit == "reorder":
            quest["stages"] = [current, first, following, *rest]
            current_index, next_index = 0, 2
        elif edit == "remove":
            quest["stages"] = [current, following, *rest]
            del quest["global_hints"][first["id"]]
            current_index, next_index = 0, 1
        else:
            inserted = {**first, "id": "fixture_inserted_round"}
            quest["stages"] = [first, inserted, current, following, *rest]
            quest["global_hints"][inserted["id"]] = quest["global_hints"][first["id"]]
            current_index, next_index = 2, 3
        quest["scene_graph"][0]["stage_refs"] = [current_index]
        quest["scene_graph"][1]["stage_refs"] = [next_index]
        path.write_text(json.dumps(quests))
        await reseed()

        await publish_snapshots(arc.sd, [arc.player])
        snapshot = [event for event in arc.events if event["type"] == E.SESSION_INIT][-1]
        (active,) = snapshot["quests"]
        index = active["current_stage"]
        assert active["stages"][index]["id"] == current["id"]
        assert active["stages"][index]["objective"] == current["objective"]
        assert active["scene_graph"] == [
            {"scene_id": "fixture_lookout_scene", "stage_refs": [index]},
            {"scene_id": "fixture_bell_scene", "stage_refs": [index + 1]},
        ]
        warm = await build_warm_layer(QUAY, arc.player, arc.sd.world_time)
        assert current["objective"] in warm
        assert f"new_stage_id={index + 1}" in warm
        result = await step(arc, index + 1)
        assert result["objective"] == following["objective"]
        row = await db_quest_queries.get_player_quest(arc.player, QUEST)
        assert row == {
            "quest_name": quest["name"],
            "stage_id": following["id"],
            "completed_stages": [first["id"], current["id"]],
        }
        player = await db_queries.get_player(arc.player)
        assert player is not None and player["xp"] == 50
        update = [event for event in arc.events if event["type"] == E.QUEST_UPDATED][-1]
        assert update["members"] == {arc.player: {"stage_id": following["id"], "objective": following["objective"]}}

    harness.run_sync(walk())


def test_removed_current_stage_names_the_orphaned_row(harness, quest_walk):
    arc = quest_walk

    async def walk():
        await step(arc, 0)
        await step(arc, 1)
        authored = json.loads(await arc.pool.fetchval("SELECT data FROM quests WHERE id=$1", QUEST))
        stages = authored["stages"]
        removed = stages.pop(1)
        await edited_quest(arc, stages)
        diagnostic = f"Player {arc.player!r} quest {QUEST!r} has missing current stage {removed['id']!r}"
        with pytest.raises(ValueError, match=diagnostic):
            await publish_snapshots(arc.sd, [arc.player])

    harness.run_sync(walk())


def test_party_completion_keeps_a_behind_guest_and_never_pays_twice(harness, quest_walk):
    arc = quest_walk

    async def walk():
        authored = json.loads(await arc.pool.fetchval("SELECT data FROM quests WHERE id=$1", QUEST))
        first, middle, last = deepcopy(authored["stages"][:3])
        last["on_complete"]["xp"] = 100
        await edited_quest(arc, [first, middle, last])

        guest = await ArcWalk().start(harness, "move_player", stage=None, origin=QUAY, destination=QUAY, quest=QUEST)
        cast(MagicMock, guest.sd.room).local_participant.publish_data.side_effect = None
        await step(guest, 0)
        await step(arc, 0)
        await step(arc, 1)
        room = cast(MagicMock, arc.sd.room)
        room.remote_participants = {guest.player: MagicMock(identity=guest.player)}
        lifecycle = _setup_party_join(room, arc.sd)
        arc.sd.multiplayer_owner = GameplayInputOwner(lifecycle, MagicMock(), MagicMock())
        harness.stack.callback(lambda: harness.run_sync(lifecycle.aclose()))
        assert await lifecycle.authorize(guest.player) is not None

        await edited_quest(arc, [middle, first, last])
        await step(arc, 2)
        assert (await step(arc, 3))["completed"]
        events = [event for event in arc.events if event["type"] == E.QUEST_UPDATED]
        assert events[-1]["members"] == {arc.player: {"completed": True}}
        paid = [event for event in arc.events if event["type"] == E.XP_AWARDED and event["player_id"] == guest.player]
        assert len(paid) == 1
        guest_row = await db_quest_queries.get_player_quest(guest.player, QUEST)
        assert guest_row is not None and guest_row["completed_stages"] == [middle["id"], last["id"]]

        await edited_quest(arc, [first, middle, last, authored["stages"][3]])
        assert await check_quest_completed(arc.player, QUEST)
        assert not await db_quest_queries.get_active_player_quests(arc.player)
        for index in (0, 3):
            refusal = await command(arc, index)
            assert refusal.is_error and f"Quest '{QUEST}' is completed" in refusal.output

        (active,) = await db_quest_queries.get_active_player_quests(guest.player)
        index = active["current_stage"]
        assert active["stages"][index]["id"] == first["id"]
        player_before = await db_queries.get_player(guest.player)
        assert player_before is not None
        await step(guest, index + 1)
        after = await db_quest_queries.get_player_quest(guest.player, QUEST)
        assert after is not None and after["stage_id"] == authored["stages"][3]["id"]
        player_after = await db_queries.get_player(guest.player)
        assert player_after is not None and player_after["xp"] == player_before["xp"]

    harness.run_sync(walk())


def test_party_members_follow_their_own_paths_from_a_shared_stage(harness, quest_walk):
    arc = quest_walk

    async def walk():
        authored = json.loads(await arc.pool.fetchval("SELECT data FROM quests WHERE id=$1", QUEST))
        first, shared, last = deepcopy(authored["stages"][:3])
        shared["on_complete"]["xp"] = 90

        async def member():
            joined = await ArcWalk().start(
                harness, "move_player", stage=None, origin=QUAY, destination=QUAY, quest=QUEST
            )
            cast(MagicMock, joined.sd.room).local_participant.publish_data.side_effect = None
            return joined

        beside, finished, newcomer = [await member() for _ in range(3)]
        await edited_quest(arc, [first, shared, last])
        await step(arc, 0)
        await step(arc, 1)
        await edited_quest(arc, [last])
        await step(finished, 0)
        assert (await step(finished, 1))["completed"]
        # The host holds the relic, so completing the shared stage carries them through this one too.
        relic = "healing_potion"
        gather = deepcopy(first) | {"id": "fixture_find_relic", "on_complete": {}}
        gather["completion_conditions"] = {"type": "item_discovered", "items": [relic], "location": QUAY}
        await db_mutations.add_inventory_item(arc.player, relic, 1, tainted=False)
        await db_mutations.set_player_flag(arc.player, f"{relic}.discovered", True)
        await edited_quest(arc, [shared, first, gather, last])
        await step(beside, 0)

        room = cast(MagicMock, arc.sd.room)
        guests = [beside.player, finished.player, newcomer.player]
        room.remote_participants = {pid: MagicMock(identity=pid) for pid in guests}
        lifecycle = _setup_party_join(room, arc.sd)
        arc.sd.multiplayer_owner = GameplayInputOwner(lifecycle, MagicMock(), MagicMock())
        harness.stack.callback(lambda: harness.run_sync(lifecycle.aclose()))
        for pid in guests:
            assert await lifecycle.authorize(pid) is not None

        assert (await step(arc, 2))["objective"] == last["objective"]
        update = [event for event in arc.events if event["type"] == E.QUEST_UPDATED][-1]
        assert update["members"] == {
            arc.player: {"stage_id": last["id"], "objective": last["objective"]},
            beside.player: {"stage_id": first["id"], "objective": first["objective"]},
            newcomer.player: {"stage_id": last["id"], "objective": last["objective"]},
        }
        paid = [event["player_id"] for event in arc.events if event["type"] == E.XP_AWARDED]
        assert sorted(paid) == sorted([arc.player, *guests])
        done = await db_quest_queries.get_player_quest(finished.player, QUEST)
        assert done is not None and done["status"] == "completed"
        assert done["completed_stages"] == [last["id"], shared["id"], gather["id"]]

    harness.run_sync(walk())


@pytest.mark.parametrize("bad", [None, -1, 8, 90, 1.5, "missing quest"])
async def test_migration_refuses_unresolvable_active_row(fresh_migrated_db, bad):
    conn = await asyncpg.connect(fresh_migrated_db)
    try:
        await seed_legacy_quest(conn)
        player = "invalid_legacy_player"
        await conn.execute("INSERT INTO players (player_id,data) VALUES ($1,'{}'::jsonb)", player)
        target = "missing_legacy_quest" if bad == "missing quest" else QUEST
        data = {} if bad is None else {"current_stage": 1 if bad == "missing quest" else bad}
        await conn.execute("INSERT INTO player_quests VALUES ($1,$2,$3::jsonb)", player, target, json.dumps(data))
        with pytest.raises(asyncpg.RaiseError, match=f"Cannot migrate player {player} quest {target}"):
            await run_migration(conn, MIGRATION)
        assert await db_quest_queries.get_player_quest(player, target, conn=conn) == data
    finally:
        await conn.close()


async def seed_legacy_quest(conn):
    authored = next(row for row in json.loads(pack_file("quests.json").read_text()) if row["id"] == QUEST)
    await conn.execute("INSERT INTO quests (id,data) VALUES ($1,$2::jsonb)", QUEST, json.dumps(authored))
    return authored, [stage["id"] for stage in authored["stages"]]


async def test_migration_preserves_decisions_and_objective_recency(fresh_migrated_db):
    conn = await asyncpg.connect(fresh_migrated_db)
    try:
        _, stages = await seed_legacy_quest(conn)
        cases = [(0, "active"), (3, "active"), (len(stages) - 1, "active"), (len(stages), "completed")]
        for index, status in cases:
            player = f"legacy_{index}"
            await conn.execute("INSERT INTO players (player_id,data) VALUES ($1,'{}'::jsonb)", player)
            await conn.execute(
                "INSERT INTO player_quests (player_id,quest_id,data,updated_at) VALUES ($1,$2,$3::jsonb,'2026-01-01')",
                player,
                QUEST,
                json.dumps({"current_stage": index, "status": status, "decisions": {"bell": "keep"}}),
            )
        await run_migration(conn, MIGRATION)
        for index, status in cases:
            player = f"legacy_{index}"
            row = await db_quest_queries.get_player_quest(player, QUEST, conn=conn)
            assert row == {
                "status": status,
                "decisions": {"bell": "keep"},
                "completed_stages": stages[:index],
                **({"stage_id": stages[index]} if status == "active" else {}),
            }
            assert await conn.fetchval("SELECT updated_at = '2026-01-01' FROM player_quests WHERE player_id=$1", player)
    finally:
        await conn.close()
