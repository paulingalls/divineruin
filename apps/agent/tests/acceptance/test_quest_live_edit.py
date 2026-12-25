# proof-family: world
import asyncio
import importlib
import json
from copy import deepcopy
from typing import cast
from unittest.mock import MagicMock

import pytest
from acceptance.greyvale_arc_walk_harness import ArcWalk
from acceptance.quest_decision_walk import command
from acceptance.quest_edit_walk import QUAY, QUEST, quest_pack_fixture, quest_walk_fixture, reseed, step  # noqa: F401

import db_content_queries
import db_mutations
import db_quest_queries
import event_types as E
from attribute_increase_events import publish_snapshots
from hollowed_hallucinations import HallucinationSelections
from participant_lifecycle import _setup_party_join
from quest_stage_reseed import PassedStageEdit, passed_stage_edits
from session_startup import GameplayInputOwner
from warm_layer import gather_warm_layer


def quest_editor(path):
    quests = json.loads(path.read_text())
    quest = next(row for row in quests if row["id"] == QUEST)
    hints = quest["global_hints"].copy()
    stages = deepcopy(quest["stages"][:6])
    for stage in stages:
        stage["objective"] = f"Listen at {stage['name']}."
        stage["completion_conditions"] = {"type": "npc_interaction", "npc": "fixture_guide", "topic": "lamps"}

    def write(*order, scenes=None):
        quest["stages"] = order
        quest["global_hints"] = {stage["id"]: hints.get(stage["id"], hints[stages[0]["id"]]) for stage in order}
        quest["scene_graph"] = [
            {"scene_id": scene, "stage_refs": [order.index(stage)]} for stage, scene in (scenes or [])
        ]
        path.write_text(json.dumps(quests))

    return stages, write


async def inspect_edit(arc, quest_pack):
    quests = json.loads(quest_pack.read_text())
    edited = next(quest for quest in quests if quest["id"] == QUEST)
    async with arc.pool.acquire() as conn, conn.transaction(readonly=True):
        return await passed_stage_edits(conn, {QUEST: edited})


async def other_player(harness):
    arc = await ArcWalk().start(harness, "move_player", stage=None, origin=QUAY, destination=QUAY, quest=QUEST)
    cast(MagicMock, arc.sd.room).local_participant.publish_data.side_effect = None

    async def cleanup():
        await arc.pool.execute("DELETE FROM players WHERE player_id=$1", arc.player)

    harness.stack.callback(lambda: harness.run_sync(cleanup()))
    return arc


async def start_at(arc, index):
    for next_index in range(index + 1):
        await step(arc, next_index)


async def init_quest(arc):
    await publish_snapshots(arc.sd, [arc.player])
    packet = [event for event in arc.events if event["type"] == E.SESSION_INIT][-1]
    (quest,) = packet["quests"]
    return packet, quest


@pytest.mark.parametrize("edit", ["inserted", "reordered"])
def test_passed_stages_follow_the_authors_order(harness, quest_walk, quest_pack, edit):
    arc = quest_walk
    (a, b, c, x, y, z), write = quest_editor(quest_pack)
    x.update(when_passed="play", on_complete={"xp": 37})
    y.update(when_passed="skip", on_complete={"xp": 83})
    z.update(when_passed="play", on_complete={"xp": 19})
    if edit == "reordered":
        b["completion_conditions"] = {"type": "location_reached", "location": "fixture_outer_quay"}

    async def walk():
        write(a, b, c, *([x, y, z] if edit == "reordered" else []))
        await reseed()
        await start_at(arc, 1)
        if edit == "reordered":
            played_x = await other_player(harness)
            await start_at(played_x, 4)
        write(a, x, y, z, b, c, scenes=[(x, "fixture_lookout_scene")])
        assert await inspect_edit(arc, quest_pack) == [
            PassedStageEdit(QUEST, x["id"], "play", 1),
            PassedStageEdit(QUEST, y["id"], "skip", 1),
            PassedStageEdit(QUEST, z["id"], "play", 1),
        ]
        await reseed()
        assert await inspect_edit(arc, quest_pack) == []

        _, quest = await init_quest(arc)
        assert quest["stages"][quest["current_stage"]]["id"] == b["id"]
        warm = await gather_warm_layer(arc.sd, arc.player, object(), HallucinationSelections())
        assert warm is not None
        warm = warm.text
        assert b["objective"] in warm
        assert quest["quest_name"] in warm
        assert "ACTIVE SCENE" not in warm and "REGISTER — The Quiet Lookout" not in warm
        assert "when_passed" not in warm

        if edit == "reordered":
            (receipt,) = (await arc.arrive("fixture_outer_quay"))["quest_updates"]
        else:
            receipt = await step(arc, 2)
        assert receipt["objective"] == x["objective"]
        packet, quest = await init_quest(arc)
        assert "when_passed" not in json.dumps(packet)
        assert quest["scene_graph"] == [{"scene_id": "fixture_lookout_scene", "stage_refs": [quest["current_stage"]]}]
        warm = await gather_warm_layer(arc.sd, arc.player, object(), HallucinationSelections())
        assert warm is not None
        warm = warm.text
        assert "REGISTER — The Quiet Lookout" in warm
        assert "Boots scrape on stone. A lookout calls from the dark." in warm
        assert warm.index("REGISTER — Region:") < warm.index("REGISTER — The Quiet Lookout")
        assert "when_passed" not in warm
        receipt = await step(arc, 3)
        assert receipt["objective"] == z["objective"]
        assert receipt["rewards_applied"] == [{"type": "xp", "amount": 37, "leveled_up": False}]
        receipt = await step(arc, 4)
        assert receipt["objective"] == c["objective"]
        assert receipt["rewards_applied"] == [{"type": "xp", "amount": 19, "leveled_up": False}]
        assert (await step(arc, 5))["completed"]
        row = await db_quest_queries.get_player_quest(arc.player, QUEST)
        assert row is not None
        assert row["completed_stages"] == [stage["id"] for stage in (a, b, x, z, c)]
        assert "detour_from" not in row

        fresh = await other_player(harness)
        for index, stage in enumerate((a, x, y, z, b, c)):
            assert (await step(fresh, index))["objective"] == stage["objective"]
        assert (await step(fresh, 6))["completed"]

    harness.run_sync(walk())


def test_edit_can_change_passed_stage_marks_during_a_detour(harness, quest_walk, quest_pack, capsys):
    arc = quest_walk
    (a, b, c, x, y, z), write = quest_editor(quest_pack)
    x["when_passed"] = z["when_passed"] = "play"
    y["when_passed"] = "skip"
    added = deepcopy(c) | {"id": "fixture_added_round", "objective": "Listen for the added round."}

    async def walk():
        write(a, b, c)
        await reseed()
        await start_at(arc, 1)
        write(a, x, y, z, b, c)
        await reseed()
        assert (await step(arc, 2))["objective"] == x["objective"]
        del z["when_passed"]
        write(a, x, y, z, b, c)
        with pytest.raises(AssertionError, match="Quest reseed failed"):
            await reseed()
        assert f"{QUEST}/{z['id']}: unanswered (1 player)" in capsys.readouterr().out
        y["when_passed"] = "play"
        z["when_passed"] = "skip"
        write(a, x, y, z, c)
        with pytest.raises(AssertionError, match="Quest reseed failed"):
            await reseed()
        assert f"{QUEST}/{b['id']}: removed (1 player)" in capsys.readouterr().out
        # A stage first authored between the detour and the stage the player left is passed too.
        write(a, x, y, z, added, b, c)
        with pytest.raises(AssertionError, match="Quest reseed failed"):
            await reseed()
        assert f"{QUEST}/{added['id']}: unanswered (1 player)" in capsys.readouterr().out
        added["when_passed"] = "skip"
        write(a, x, y, z, added, b, c)
        await reseed()
        for index, stage in enumerate((y, c), 3):
            assert (await step(arc, index))["objective"] == stage["objective"]

    harness.run_sync(walk())


@pytest.mark.parametrize("edit", ["remove-stage-after-completion", "rename-option-while-active"])
def test_reseed_refuses_to_forget_a_player_choice(harness, quest_walk, quest_pack, capsys, edit):
    arc = quest_walk
    (choice, following, *_), write = quest_editor(quest_pack)
    options = {
        "ring": {"description": "Ring the bell.", "effects": []},
        "carry": {"description": "Carry the bell.", "effects": []},
    }
    choice["completion_conditions"] = {"type": "decision_made", "decision": "bell_choice", "options": options}

    async def walk():
        write(choice, following)
        await reseed()
        await step(arc, 0)
        receipt = await command(arc, 1, "ring")
        assert not receipt.is_error, receipt.output
        if edit == "remove-stage-after-completion":
            assert (await step(arc, 2))["completed"]
            write(following)
        else:
            options["ring_here"] = options.pop("ring")
            write(choice, following)

        with pytest.raises(AssertionError, match="Quest reseed failed"):
            await reseed()
        diagnostic = f"{QUEST}/{choice['id']}: missing remembered decision bell_choice=ring (1 player)"
        assert diagnostic in capsys.readouterr().out

    harness.run_sync(walk())


@pytest.mark.parametrize("edit", ["inserted", "reordered", "unmarked", "removed"])
def test_reseed_refuses_unanswered_edits_and_current_stage_removal(harness, quest_walk, quest_pack, capsys, edit):
    arc = quest_walk
    (a, b, c, x, _, _), write = quest_editor(quest_pack)
    if edit == "unmarked":
        x["when_passed"] = "play"
    original = {
        "inserted": (a, b, c),
        "reordered": (a, b, x, c),
        "unmarked": (a, x, b, c),
        "removed": (a, b, c),
    }[edit]

    async def walk():
        write(a, b, c) if edit == "unmarked" else write(*original)
        await reseed()
        also_affected, earlier, finished = [await other_player(harness) for _ in range(3)]
        for player in (arc, also_affected):
            await start_at(player, 1)
        await start_at(earlier, 0)
        await start_at(finished, len(original) - (edit == "unmarked"))
        if edit == "unmarked":
            write(*original)
            await reseed()
            del x["when_passed"]
        elif edit == "reordered":
            already_played = await other_player(harness)
            await start_at(already_played, 3)

        changed = b if edit == "removed" else x
        write(a, c) if edit == "removed" else write(a, x, b, c)

        async def rows():
            return await arc.pool.fetch("SELECT * FROM quests ORDER BY id"), await arc.pool.fetch(
                "SELECT * FROM player_quests ORDER BY quest_id, player_id"
            )

        before = await rows()
        with pytest.raises(AssertionError, match="Quest reseed failed"):
            await reseed()
        outcome = "removed" if edit == "removed" else "unanswered"
        assert f"{QUEST}/{changed['id']}: {outcome} (2 players)" in capsys.readouterr().out
        assert await rows() == before

        if edit == "reordered":
            await step(already_played, 4)
        await arc.pool.execute(
            "DELETE FROM players WHERE player_id = ANY($1::text[])",
            [player.player for player in (arc, also_affected, earlier)],
        )
        await reseed()
        assert (
            json.loads(await arc.pool.fetchval("SELECT data FROM quests WHERE id=$1", QUEST))["stages"]
            != json.loads(next(row["data"] for row in before[0] if row["id"] == QUEST))["stages"]
        )

    harness.run_sync(walk())


def test_late_joiner_skips_preexisting_unmarked_stages_after_detour(harness, quest_walk, quest_pack):
    arc = quest_walk
    (a, b, c, x, late, _), write = quest_editor(quest_pack)
    a["on_complete"] = {"xp": 10}
    x["when_passed"] = "play"

    async def walk():
        write(late, a, b, c)
        await reseed()
        await start_at(arc, 1)
        guest = await other_player(harness)
        room = cast(MagicMock, arc.sd.room)
        room.remote_participants = {guest.player: MagicMock(identity=guest.player)}
        lifecycle = _setup_party_join(room, arc.sd)
        arc.sd.multiplayer_owner = GameplayInputOwner(lifecycle, MagicMock(), MagicMock())
        harness.stack.callback(lambda: harness.run_sync(lifecycle.aclose()))
        assert await lifecycle.authorize(guest.player) is not None
        assert (await step(arc, 2))["objective"] == b["objective"]
        write(x, late, a, b, c)
        assert await inspect_edit(arc, quest_pack) == [PassedStageEdit(QUEST, x["id"], "play", 2)]
        await reseed()
        assert (await step(guest, 2))["objective"] == x["objective"]
        assert (await step(guest, 3))["objective"] == c["objective"]

    harness.run_sync(walk())


async def wait_for_quest_lock(pool, connection_pid, operation: asyncio.Task) -> None:
    async with asyncio.timeout(10):
        while not operation.done():
            if await pool.fetchval("SELECT cardinality(pg_blocking_pids($1)) > 0", connection_pid):
                return
            await asyncio.sleep(0)


@pytest.mark.parametrize("seed_first", [True, False], ids=["seed-first", "advance-first"])
def test_reseed_and_advance_serialize_quest_changes(harness, quest_walk, quest_pack, capsys, monkeypatch, seed_first):
    arc = quest_walk
    (a, b, c, d, _, _), write = quest_editor(quest_pack)

    async def walk():
        write(a, b, c, d)
        await reseed()
        await start_at(arc, 1)
        cached = await db_content_queries.get_quest(QUEST)
        assert cached is not None and cached["stages"][2]["id"] == c["id"]
        write(a, b, d)

        seed = importlib.import_module("seed_content")
        entered = asyncio.Event()
        release = asyncio.Event()
        advance_finished = asyncio.Event()
        loop = asyncio.get_running_loop()
        waiting_pid = loop.create_future()
        compare = seed.passed_stage_edits
        lock = seed.lock_quest_progress
        get_progress = db_quest_queries.get_player_quest
        save_progress = db_mutations.set_player_quest

        catalogs = importlib.import_module("seed_catalogs")
        invalidate = catalogs.invalidate_content_cache

        async def invalidate_after_advance():
            # Keep the previous cache image visible after the seed transaction commits.
            await advance_finished.wait()
            await invalidate()

        async def pause_seed(conn, quests):
            findings = await compare(conn, quests)
            entered.set()
            await release.wait()
            return findings

        async def see_advance(*args, conn=None, for_update=False):
            if for_update and not waiting_pid.done():
                assert conn is not None
                waiting_pid.set_result(conn.get_server_pid())
            return await get_progress(*args, conn=conn, for_update=for_update)

        async def pause_advance(*args, **kwargs):
            await save_progress(*args, **kwargs)
            entered.set()
            await release.wait()

        async def see_seed(conn, quest_ids):
            waiting_pid.set_result(conn.get_server_pid())
            await lock(conn, quest_ids)

        if seed_first:
            monkeypatch.setattr(catalogs, "invalidate_content_cache", invalidate_after_advance)
            monkeypatch.setattr(seed, "passed_stage_edits", pause_seed)
            monkeypatch.setattr(db_quest_queries, "get_player_quest", see_advance)
            first, second = reseed, lambda: step(arc, 2)
        else:
            monkeypatch.setattr(db_mutations, "set_player_quest", pause_advance)
            monkeypatch.setattr(seed, "lock_quest_progress", see_seed)
            first, second = lambda: step(arc, 2), reseed

        leading = asyncio.create_task(first())
        following = None
        try:
            await asyncio.wait_for(entered.wait(), timeout=10)
            following = asyncio.create_task(second())
            if seed_first:
                following.add_done_callback(lambda _: advance_finished.set())
            await wait_for_quest_lock(arc.pool, await asyncio.wait_for(waiting_pid, timeout=10), following)
        finally:
            release.set()
            if following is None:
                advance_finished.set()
            await asyncio.gather(leading, *([following] if following is not None else []), return_exceptions=True)

        leading.result()
        assert following is not None
        if seed_first:
            receipt = following.result()
            assert receipt is not None and receipt["objective"] == d["objective"]
        else:
            with pytest.raises(AssertionError, match="Quest reseed failed"):
                following.result()
            assert f"{QUEST}/{c['id']}: removed (1 player)" in capsys.readouterr().out

    harness.run_sync(walk())
