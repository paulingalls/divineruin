"""Relocations through registered quests, scene reads, and catalog changes."""

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from _kismet_fate_fixtures import game_tools
from acceptance._seed_snapshot import seed_content, seed_local_release
from acceptance.content_plan_state import plan_command, read_catalog, release, removable_rows, write_catalog
from acceptance.quest_marker_walk import marker_case, replay_quest_marker
from acceptance.release_rollback_cli import rollback
from acceptance.release_snapshot_fixtures import apply, replace_row
from acceptance.release_snapshot_fixtures import authored_release as authored_release
from acceptance.seeds import seed_player
from acceptance.test_release_rollback import admit_rollback
from acceptance.test_world_effects import CHOICE, GUIDE, LOFT, PATH, PIER, QUAY, RAISE, READY, advance, move_destination
from acceptance.test_world_effects import local_release as local_release
from acceptance.test_world_effects import world as world
from livekit.agents.llm import ToolError
from sample_fixtures import make_context, make_mock_room, published_payloads

import aethos_clock
import db
import db_queries
import event_types as E
from attribute_increase_events import publish_snapshots
from check_tools import check
from db_transactions import write_transaction
from hollowed_hallucinations import HallucinationSelections
from movement_tools import move_player
from npc_moves import move_npc
from query_tools import query_info
from quest_tools import update_quest
from scene_tools import enter_location
from warm_layer import gather_warm_layer

BELL = "fixture_bell"
LAMP_ROUNDS = "fixture_lamp_rounds"
LOFT_NAME = "Bell Watch"
MOVE = f"move_npc:{GUIDE}:{LOFT}"
NPC_MOVES_LOCK_WAIT = """
    SELECT EXISTS (SELECT 1 FROM pg_locks WHERE relation = 'public.npc_moves'::regclass AND NOT granted)
"""


@asynccontextmanager
async def quest_edit(pool, quest_id: str) -> AsyncIterator[dict]:
    original = await pool.fetchval("SELECT data FROM quests WHERE id=$1", quest_id)
    quest = json.loads(original)
    try:
        yield quest
    finally:
        await pool.execute("UPDATE quests SET data=$2::jsonb WHERE id=$1", quest_id, original)


async def save_quest(pool, quest: dict) -> None:
    await pool.execute("UPDATE quests SET data=$2::jsonb WHERE id=$1", quest["id"], json.dumps(quest))


def point_at_guide(stage: dict) -> None:
    stage["completion_conditions"] = {"type": "npc_interaction", "npc": GUIDE, "topic": "lamps"}
    stage["target_location_id"] = QUAY


async def marker(session, player: str) -> dict:
    await publish_snapshots(session, [player])
    return [packet for packet in published_payloads(session.room) if packet["type"] == E.SESSION_INIT][-1]


async def test_other_party_finds_guide_and_refreshed_marker_at_the_loft(world, set_aethos_clock) -> None:
    pool, new_session = world
    _, _, finish = await new_session()
    player, session, other = await new_session()
    call_check = game_tools(session, check)
    async with quest_edit(pool, LAMP_ROUNDS) as quest:
        stage = quest["stages"][0]
        point_at_guide(stage)
        await save_quest(pool, quest)
        await advance(other, LAMP_ROUNDS, 0)
        before = await marker(session, player)
        assert (await other("query_info", kind="npc", target_id=GUIDE))["current_location"]["id"] == QUAY

        past = aethos_clock.now()
        set_aethos_clock(13)
        await advance(finish, stage=0)
        assert (await finish("move_player", destination_id=PATH))["quest_updates"][0]["completed"]
        assert GUIDE in {npc["id"] for npc in await db_queries.get_npcs_at_location(QUAY, instant=past)}
        with pytest.raises(ToolError, match="isn't here right now"):
            await advance(other, BELL, 0)
        with pytest.raises(ToolError, match=f"{LOFT_NAME}.*{LOFT}"):
            await call_check(
                "check",
                roll={
                    "kind": "social",
                    "npc_id": GUIDE,
                    "skill": "persuasion",
                    "difficulty": "easy",
                    "synergy_context": "none",
                },
            )

        cases = [marker_case(player, LAMP_ROUNDS, [before], stage["id"], QUAY)]
        for hour in (13, 23):
            set_aethos_clock(hour)
            quay = await other("enter_location", location_id=QUAY)
            assert all(row["id"] != GUIDE for key in ("npcs", "targets", "away_npcs") for row in quay[key])
            loft = await other("enter_location", location_id=LOFT)
            for key in ("npcs", "targets"):
                assert GUIDE in {row["id"] for row in loft[key]}
            fact = await other("query_info", kind="npc", target_id=GUIDE)
            assert fact["current_location"] == {"id": LOFT, "name": LOFT_NAME}
            assert "returns_at" not in fact
            cases.append(marker_case(player, LAMP_ROUNDS, [before, await marker(session, player)], stage["id"], LOFT))
        await replay_quest_marker(*cases)

        warm = await gather_warm_layer(session, player, object(), HallucinationSelections())
        assert warm is not None and "Neri (" not in warm.text
        assert "Neri offers The Tide Bell" not in warm.text
        for destination in (PATH, PIER, LOFT):
            assert (await other("move_player", destination_id=destination))["moved"]
        warm = await gather_warm_layer(session, player, object(), HallucinationSelections())
        assert warm is not None and "Neri (" in warm.text
        assert "Neri offers The Tide Bell" in warm.text
        fact = await other("query_info", kind="npc", target_id=GUIDE)
        assert BELL in {offer["id"] for offer in fact["quest_offers"]}
        assert (await advance(other, BELL, 0))["new_stage"] == 0


async def test_option_move_retargets_the_next_stage_before_commit(world, set_aethos_clock) -> None:
    pool, new_session = world
    _, _, finish = await new_session()
    await advance(finish, stage=0)
    await advance(finish)
    set_aethos_clock(13)
    player, session, call = await new_session(LOFT)
    async with quest_edit(pool, CHOICE) as quest:
        opening, followup = quest["stages"]
        opening["completion_conditions"]["options"]["raise"]["effects"].append(f"move_npc:{GUIDE}:{PIER}")
        point_at_guide(followup)
        await save_quest(pool, quest)
        await advance(call, CHOICE, 0)
        initial = await marker(session, player)
        assert (await advance(call, CHOICE, 1, "raise"))["new_stage"] == 1
        update = [packet for packet in published_payloads(session.room) if packet["type"] == E.QUEST_UPDATED][-1]
        assert update["target_location_id"] == PIER
        assert update["members"][player]["target_location_id"] == PIER
        await replay_quest_marker(marker_case(player, CHOICE, [initial, update], followup["id"], PIER))
        loft = await call("enter_location", location_id=LOFT)
        assert GUIDE not in {row["id"] for row in loft["npcs"]}
        assert (await call("query_info", kind="npc", target_id=GUIDE))["current_location"]["id"] == PIER


async def quest_session(player: str):
    pool = await db.get_pool()
    await seed_player(pool, player_id=player, location_id=QUAY)
    session = make_context(player, location_id=QUAY, room=make_mock_room()).userdata
    return game_tools(session, update_quest, enter_location, query_info, move_player)


async def finish_signal(call) -> None:
    await advance(call, RAISE, 0)
    assert (await call("move_player", destination_id=PATH))["quest_updates"][0]["completed"]


async def test_release_rollback_and_reseed_keep_shared_effects(
    authored_release: Path, fresh_migrated_db: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dsn = fresh_migrated_db
    first = await apply(dsn)
    call = await quest_session("move_earner")
    await finish_signal(call)
    replace_row(authored_release, "npcs", GUIDE, schedule={"00:00-24:00": "fixture_outer_quay"})
    second = await apply(dsn)

    async def observe(label: str, authored_room: str) -> None:
        pool = await db.get_pool()
        assert (
            await pool.fetchval("SELECT data->'schedule'->>'00:00-24:00' FROM public.npcs WHERE id=$1", GUIDE)
            == authored_room
        )
        observer = await quest_session(label)
        assert (await observer("query_info", kind="npc", target_id=GUIDE))["current_location"]["id"] == LOFT
        assert (await observer("move_player", destination_id=PATH))["moved"]
        assert (await observer("move_player", destination_id=PIER))["moved"]
        assert await pool.fetchval("SELECT data->>'value' FROM public.world_flags WHERE flag_name=$1", READY) == "true"

    assert second > first
    await observe("after_release", "fixture_outer_quay")
    path = tmp_path / "rollback.json"
    result = rollback(first, path)
    assert result.returncode == 0, result.stderr
    assert await admit_rollback(path, dsn, monkeypatch) > second
    await observe("after_rollback", QUAY)
    await seed_local_release(dsn)
    await observe("after_reseed", "fixture_outer_quay")


@pytest.mark.parametrize("reason", ["location was retired", "has merchant stock"])
async def test_release_ends_unsupported_move(
    authored_release: Path, fresh_migrated_db: str, tmp_path: Path, capsys: pytest.CaptureFixture[str], reason: str
) -> None:
    dsn = fresh_migrated_db
    await apply(dsn)
    await finish_signal(await quest_session("move_earner"))
    remove_authored_move(authored_release)
    if reason == "location was retired":
        retire_loft(authored_release)
    else:
        replace_row(authored_release, "npcs", GUIDE, inventory_pool="fixture_quay_stock")
    artifact = release(authored_release, tmp_path / "ended.json")
    result = plan_command(artifact)
    assert result.returncode == 0, result.stderr
    diagnostic = f"NPC move {GUIDE} to {LOFT} ended: {reason}"
    assert diagnostic in result.stdout
    await apply(dsn)
    assert diagnostic in capsys.readouterr().out
    observer = await quest_session("after_ended_move")
    assert (await observer("query_info", kind="npc", target_id=GUIDE))["current_location"]["id"] == QUAY


def remove_authored_move(content: Path) -> None:
    quest = replace_row(content, "quests", RAISE)
    quest["stages"][0]["on_complete"]["world_effects"].remove(MOVE)
    replace_row(content, "quests", RAISE, stages=quest["stages"])


def retire_loft(content: Path) -> None:
    locations = read_catalog(content, "locations")
    loft = next(row for row in locations if row["id"] == LOFT)
    loft["retired"] = {"successor": PIER}
    for field in ("requires", "blocked_hint", "open_hint"):
        del loft[field]
    pier = next(row for row in locations if row["id"] == PIER)
    del pier["exits"]["loft"]
    write_catalog(content, "locations", locations)

    quests = read_catalog(content, "quests")
    for quest in quests:
        for stage in quest["stages"]:
            effects = stage["on_complete"].get("world_effects", [])
            if (unlock := f"unlock_location:{LOFT}") in effects:
                effects.remove(unlock)
            condition = stage["completion_conditions"]
            if condition.get("location") == LOFT:
                condition["location"] = PIER
    write_catalog(content, "quests", quests)


async def test_old_release_cannot_restore_move_to_retired_place(
    authored_release: Path, fresh_migrated_db: str, caplog: pytest.LogCaptureFixture
) -> None:
    dsn = fresh_migrated_db
    first = await apply(dsn)
    old = await db.open_content_handle(first)
    db.use_content_handle(old)
    try:
        call = await quest_session("old_session")
        remove_authored_move(authored_release)
        retire_loft(authored_release)
        assert await apply(dsn) > first
        await finish_signal(call)
        assert await move_destination(old.pool) is None
        assert f"Skipped NPC move {GUIDE} to {LOFT}: location was retired" in caplog.text
    finally:
        db.use_content_handle(None)
        await old.close()


async def test_older_release_reads_a_move_to_an_unknown_room_as_away(
    authored_release: Path, fresh_migrated_db: str
) -> None:
    dsn = fresh_migrated_db
    old = await db.open_content_handle(await apply(dsn))
    try:
        removable_rows(authored_release)
        quest = replace_row(authored_release, "quests", RAISE)
        effects = quest["stages"][0]["on_complete"]["world_effects"]
        effects[effects.index(MOVE)] = f"move_npc:{GUIDE}:fixture_plan_location"
        replace_row(authored_release, "quests", RAISE, stages=quest["stages"])
        await apply(dsn)
        await finish_signal(await quest_session("new_session"))
        db.use_content_handle(old)
        observer = await quest_session("old_observer")
        quay = await observer("enter_location", location_id=QUAY)
        assert all(row["id"] != GUIDE for key in ("npcs", "targets", "away_npcs") for row in quay[key])
        assert (await observer("query_info", kind="npc", target_id=GUIDE))["current_location"] is None
    finally:
        db.use_content_handle(None)
        await old.close()


async def test_seed_waits_for_uncommitted_move_before_retiring_its_location(
    authored_release: Path, fresh_migrated_db: str, capsys: pytest.CaptureFixture[str]
) -> None:
    dsn = fresh_migrated_db
    await apply(dsn)
    remove_authored_move(authored_release)
    retire_loft(authored_release)
    pool = await db.get_pool()
    async with asyncio.timeout(15), asyncio.TaskGroup() as tasks:
        async with write_transaction(pool) as writer:
            await move_npc(GUIDE, LOFT, aethos_clock.now(), writer)
            applying = tasks.create_task(apply(dsn))
            while not applying.done() and not await pool.fetchval(NPC_MOVES_LOCK_WAIT):
                await asyncio.sleep(0.02)
    assert await move_destination(pool) is None
    assert f"NPC move {GUIDE} to {LOFT} ended: location was retired" in capsys.readouterr().out


async def test_move_waits_for_a_seed_that_retires_its_location(authored_release: Path, fresh_migrated_db: str) -> None:
    await apply(fresh_migrated_db)
    remove_authored_move(authored_release)
    retire_loft(authored_release)
    pool = await db.get_pool()

    async def move() -> None:
        async with write_transaction(pool) as writer:
            await move_npc(GUIDE, LOFT, aethos_clock.now(), writer)

    async with asyncio.timeout(15), asyncio.TaskGroup() as tasks:
        async with write_transaction(pool) as seeding:
            await seed_content.seed(seeding, production=True)
            moving = tasks.create_task(move())
            while not moving.done() and not await pool.fetchval(NPC_MOVES_LOCK_WAIT):
                await asyncio.sleep(0.02)
    assert await move_destination(pool) is None
