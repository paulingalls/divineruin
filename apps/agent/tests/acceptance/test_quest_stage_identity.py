# proof-family: world
import json
import os
from copy import deepcopy
from typing import cast
from unittest.mock import MagicMock

import asyncpg
import pytest
from acceptance._gate_party import connect_gate_party
from acceptance.greyvale_arc_walk_harness import ArcWalk
from acceptance.migration_fixtures import run_migration
from acceptance.play_event_rows import ledger_rows
from acceptance.quest_decision_walk import command
from acceptance.quest_edit_walk import QUAY, QUEST, quest_pack_fixture, quest_walk_fixture, reseed, step  # noqa: F401
from acceptance.quest_marker_walk import marker_case, replay_quest_marker
from authored_event_fixture import authored_event, install_events
from pack_files import pack_file

import db
import db_mutations
import db_queries
import db_quest_queries
import event_types as E
from attribute_increase_events import publish_snapshots
from hollowed_hallucinations import HallucinationSelections
from mentor_requirements import check_quest_completed
from participant_lifecycle import _setup_party_join
from rules_engine import XP_FOR_LEVEL
from session_startup import GameplayInputOwner
from warm_layer import gather_warm_layer

MIGRATION = "108_quest_stage_identity.sql"


async def edited_quest(arc, stages, *, scenes=()):
    image = json.loads(await arc.pool.fetchval("SELECT data FROM quests WHERE id=$1", QUEST))
    image["stages"] = stages
    image["scene_graph"] = list(scenes)
    await arc.pool.execute("UPDATE quests SET data=$2::jsonb WHERE id=$1", QUEST, json.dumps(image))
    redis = await db.get_redis()
    await redis.delete(f"{os.environ['CONTENT_CACHE_PREFIX']}quest:{QUEST}")


@pytest.mark.parametrize("edit", ["reorder", "remove", "insert"])
def test_reseed_retains_live_stage(harness, quest_walk, quest_pack, edit):
    arc = quest_walk
    path = quest_pack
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
            inserted = {**first, "id": "fixture_inserted_round", "when_passed": "skip"}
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
        warm = await gather_warm_layer(arc.sd, arc.player, object(), HallucinationSelections())
        assert warm is not None
        warm = warm.text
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
        await arc.pool.execute(
            "UPDATE players SET data = jsonb_set(data, '{xp}', to_jsonb($2::int)) WHERE player_id=$1",
            arc.player,
            XP_FOR_LEVEL[3] - 1,
        )
        await step(arc, 2)
        assert (await step(arc, 3))["completed"]
        events = [event for event in arc.events if event["type"] == E.QUEST_UPDATED]
        assert events[-1]["members"] == {arc.player: {"completed": True}}
        paid = [event for event in arc.events if event["type"] == E.XP_AWARDED and event["player_id"] == guest.player]
        assert len(paid) == 1
        assert await ledger_rows(arc.pool, arc.player, "quest") == [
            (None, {"quest_id": QUEST, "old_stage": old, "new_stage": new})
            for old, new in [
                (None, first["id"]),
                (first["id"], middle["id"]),
                (middle["id"], last["id"]),
                (last["id"], None),
            ]
        ]
        assert await ledger_rows(arc.pool, guest.player, "quest") == [
            (None, {"quest_id": QUEST, "old_stage": None, "new_stage": first["id"]})
        ]
        (_, host_xp) = (await ledger_rows(arc.pool, arc.player, "xp"))[-1]
        assert host_xp == {"source": QUEST, "amount": paid[0]["amount"], "level_before": 2, "level_after": 3}
        (xp,) = await ledger_rows(arc.pool, guest.player, "xp")
        assert xp == (None, {"source": QUEST, "amount": paid[0]["amount"], "level_before": 2, "level_after": 2})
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


@pytest.mark.parametrize("beside_target", ["fixture_cave", None], ids=["own-places", "removed"])
def test_party_members_follow_their_own_paths_from_a_shared_stage(harness, quest_walk, beside_target):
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

        shared["target_location_id"] = "fixture_inn"
        for stage in (first, last):
            stage.pop("target_location_id", None)
        if beside_target is None:
            first["target_location_id"] = "fixture_cave"
        await edited_quest(arc, [shared, first, gather, last])
        start = len(arc.events)
        await publish_snapshots(arc.sd, [arc.player, beside.player])
        snapshots = {
            event["character"]["player_id"]: event for event in arc.events[start:] if event["type"] == E.SESSION_INIT
        }
        last["target_location_id"] = "fixture_inn"
        first.pop("target_location_id", None)
        if beside_target is not None:
            first["target_location_id"] = beside_target
        await edited_quest(arc, [shared, first, gather, last])

        assert (await step(arc, 2))["objective"] == last["objective"]
        update = [event for event in arc.events if event["type"] == E.QUEST_UPDATED][-1]
        await replay_quest_marker(
            marker_case(beside.player, QUEST, [snapshots[beside.player], update], first["id"], beside_target),
            marker_case(arc.player, QUEST, [snapshots[arc.player], update], last["id"], "fixture_inn"),
        )
        final = {"stage_id": last["id"], "objective": last["objective"], "target_location_id": "fixture_inn"}
        beside_place = {"stage_id": first["id"], "objective": first["objective"]}
        if beside_target is not None:
            beside_place["target_location_id"] = beside_target
        assert update["members"] == {arc.player: final, beside.player: beside_place, newcomer.player: final}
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
        cases = [(0, False), (3, False), (len(stages) - 1, False), (len(stages), True)]
        for index, completed in cases:
            player = f"legacy_{index}"
            await conn.execute("INSERT INTO players (player_id,data) VALUES ($1,'{}'::jsonb)", player)
            await conn.execute(
                "INSERT INTO player_quests (player_id,quest_id,data,updated_at) VALUES ($1,$2,$3::jsonb,'2026-01-01')",
                player,
                QUEST,
                json.dumps(
                    {"current_stage": index, "decisions": {"bell": "keep"}}
                    | ({"status": "completed"} if completed else {})
                ),
            )
        await run_migration(conn, MIGRATION)
        for index, completed in cases:
            player = f"legacy_{index}"
            row = await db_quest_queries.get_player_quest(player, QUEST, conn=conn)
            assert row == {
                "decisions": {"bell": "keep"},
                "completed_stages": stages[:index],
                **({"status": "completed"} if completed else {"stage_id": stages[index]}),
            }
            assert await conn.fetchval("SELECT updated_at = '2026-01-01' FROM player_quests WHERE player_id=$1", player)

        assert await conn.fetchval(
            "UPDATE player_quests SET data = data WHERE player_id=$1 RETURNING updated_at > '2026-01-01'",
            "legacy_0",
        )
    finally:
        await conn.close()


@pytest.mark.parametrize("path", ["detour", "later-with-guest"])
def test_event_stage_matches_the_current_primary_stage(harness, quest_walk, monkeypatch, path):
    arc = quest_walk

    async def walk():
        await step(arc, 0)
        await step(arc, 1)
        quest = json.loads(await arc.pool.fetchval("SELECT data FROM quests WHERE id=$1", QUEST))
        first, middle, final, *rest = quest["stages"]
        expected = None
        if path == "detour":
            detour = {**first, "id": "fixture_extra_round", "when_passed": "play"}
            await edited_quest(arc, [detour, first, middle, final, *rest])
            index = 2
            expected = detour["id"]
        else:
            guest = await ArcWalk().start(
                harness, "move_player", stage=None, origin=QUAY, destination=QUAY, quest=QUEST
            )
            cast(MagicMock, guest.sd.room).local_participant.publish_data.side_effect = None
            try:
                await step(guest, 0)
                await step(guest, 1)
                await step(arc, 2)
                await connect_gate_party(arc.sd, arc.player, guest.player, monkeypatch)
            finally:
                harness.stack.callback(
                    lambda: harness.run_sync(
                        arc.pool.execute("DELETE FROM public.players WHERE player_id = $1", guest.player)
                    )
                )
            index = 3
            expected = rest[0]["id"]

        cue = "The middle lamp sputters."
        negative = authored_event(
            QUAY,
            cue,
            trigger={
                "moments": ["quest_stage_changed"],
                "location_id": QUAY,
                "condition": {"quest_stage_exact": {"quest": QUEST, "stage": middle["id"]}},
            },
        )
        condition = {"quest_stage_exact": {"quest": QUEST, "stage": expected}}
        positive = authored_event(
            QUAY,
            "The round is marked.",
            trigger={
                "moments": ["quest_stage_changed"],
                "location_id": QUAY,
                "condition": condition,
            },
        )

        async with install_events(negative, positive):
            result = await step(arc, index)
            assert [cue["description"] for cue in result["authored_events"]["cues"]] == [positive["description"]]
        if path == "detour":
            progress = await db_quest_queries.get_player_quest(arc.player, QUEST)
            assert progress is not None and (progress["stage_id"], progress["detour_from"]) == (expected, middle["id"])

    harness.run_sync(walk())
