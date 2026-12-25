# proof-family: catalog-seeding
"""Apply and preview omissions against a migrated world."""

from pathlib import Path

import asyncpg
import pytest
from _kismet_fate_fixtures import game_tools
from acceptance._seed_snapshot import seed_content
from acceptance.content_plan_state import plan_command, read_catalog, release, snapshot, write_catalog
from acceptance.first_episode_harness import episode, prepare_persisted_player
from acceptance.release_snapshot_fixtures import apply, replace_row
from acceptance.release_snapshot_fixtures import authored_release as authored_release
from acceptance.seeds import seed_player_with_pools
from acceptance.test_content_retirement import retire_destination
from pack_files import edit_plain_words
from sample_fixtures import make_context

import db
import db_mutations
import db_queries
from merchant_tools import query_merchant_inventory
from movement_tools import move_player
from patron_gateway import destinations
from production_preflight import load_catalogs
from quest_tools import update_quest
from session_versions import capture

ITEM = "fixture_removal_item"
REGION = "fixture_removal_region"
MATERIAL = "fixture_removal_material"


def append_item(content: Path) -> None:
    rows = read_catalog(content, "items")
    write_catalog(content, "items", [*rows, dict(rows[0], id=ITEM)])


def omit(content: Path, table: str, identity: str) -> None:
    rows = read_catalog(content, table)
    write_catalog(content, table, [row for row in rows if row["id"] != identity])


async def assert_refusal(
    conn: asyncpg.Connection,
    content: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    diagnostic: str,
    line: str,
) -> None:
    artifact = release(content, tmp_path / "omission.json")
    monkeypatch.setenv("CONTENT_RELEASE", str(artifact))
    before = await snapshot(conn)
    result = plan_command(artifact)
    assert result.returncode == 0, result.stderr
    assert "Production seed would refuse this release and write nothing:" in result.stdout
    assert diagnostic in result.stdout
    assert line in result.stdout
    with pytest.raises(SystemExit) as refusal:
        await seed_content.main()
    assert refusal.value.code == 1
    assert diagnostic in capsys.readouterr().out
    assert await snapshot(conn) == before


async def test_prior_retirement_and_distinct_holders(
    authored_release: Path,
    fresh_migrated_db: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    content = authored_release
    originals = read_catalog(content, "items")
    append_item(content)
    await apply(fresh_migrated_db)
    write_catalog(content, "items", originals)
    conn = await asyncpg.connect(fresh_migrated_db)
    try:
        await assert_refusal(
            conn,
            content,
            tmp_path,
            monkeypatch,
            capsys,
            f"items.json: {ITEM}: must be retired before removal (0 players)",
            f"{ITEM}: refused | players (0)",
        )
        monkeypatch.delenv("CONTENT_RELEASE")
        append_item(content)
        replace_row(content, "items", ITEM, retired={})
        marked = plan_command(release(content, tmp_path / "marked.json"))
        assert marked.returncode == 0, marked.stderr
        assert f"{ITEM}: retired [retired] | players (0)" in marked.stdout
        await apply(fresh_migrated_db)
        await conn.execute(
            """INSERT INTO players (player_id, data)
            VALUES ('stacks', '{}'), ('equipped', $1::jsonb)""",
            '{"equipment":{"main_hand":{"id":"' + ITEM + '"}}}',
        )
        for tainted in (False, True):
            await db_mutations.add_inventory_item("stacks", ITEM, 1, tainted=tainted, conn=conn)
        write_catalog(content, "items", originals)
        await assert_refusal(
            conn,
            content,
            tmp_path,
            monkeypatch,
            capsys,
            f"items.json: {ITEM}: still held (2 players)",
            f"{ITEM}: refused | players (2) [equipped, stacks]",
        )
    finally:
        await conn.close()


async def test_old_dm_session_blocks_removal_but_worker_does_not(
    authored_release: Path,
    fresh_migrated_db: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    content = authored_release
    append_item(content)
    for table, identity in (("regions", REGION), ("materials_catalog", MATERIAL)):
        rows = read_catalog(content, table)
        write_catalog(content, table, [*rows, dict(rows[0], id=identity)])
    first = await apply(fresh_migrated_db)
    await capture()
    worker = await db.open_content_handle(first)
    try:
        replace_row(content, "items", ITEM, retired={})
        await apply(fresh_migrated_db)
        await apply(fresh_migrated_db)
        omit(content, "items", ITEM)
        conn = await asyncpg.connect(fresh_migrated_db)
        try:
            await assert_refusal(
                conn,
                content,
                tmp_path,
                monkeypatch,
                capsys,
                f"items.json: {ITEM}: older content release {first} has a live DM session (0 players)",
                f"{ITEM}: refused | players (0)",
            )
            await db.close_all()
            await capture()
            monkeypatch.delenv("CONTENT_RELEASE")
            omit(content, "regions", REGION)
            latest = await apply(fresh_migrated_db)
            assert not await conn.fetchval("SELECT EXISTS (SELECT FROM regions WHERE id=$1)", REGION)
            assert not await conn.fetchval("SELECT EXISTS (SELECT FROM items WHERE id=$1)", ITEM)
            assert not await conn.fetchval(f"SELECT EXISTS (SELECT FROM content_r{latest}.items WHERE id=$1)", ITEM)
            assert await worker.pool.fetchval("SELECT EXISTS (SELECT FROM items WHERE id=$1)", ITEM)
            # The live session can still gather a material that has no retirement mark.
            omit(content, "materials_catalog", MATERIAL)
            await assert_refusal(
                conn,
                content,
                tmp_path,
                monkeypatch,
                capsys,
                f"materials_catalog.json: {MATERIAL}: content release {latest - 1} has a live DM session (0 players)",
                f"{MATERIAL}: refused | players (0)",
            )
            await db.close_all()
            await apply(fresh_migrated_db)
            assert not await conn.fetchval("SELECT EXISTS (SELECT FROM materials_catalog WHERE id=$1)", MATERIAL)
        finally:
            await conn.close()
    finally:
        await worker.close()


async def test_foreign_key_alone_holds_a_region(
    authored_release: Path,
    fresh_migrated_db: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    content = authored_release
    regions = read_catalog(content, "regions")
    write_catalog(content, "regions", [*regions, dict(regions[0], id=REGION)])
    await apply(fresh_migrated_db)
    write_catalog(content, "regions", regions)
    conn = await asyncpg.connect(fresh_migrated_db)
    try:
        await conn.execute(
            """CREATE TABLE player_region_probe (
                player_id text REFERENCES players(player_id), region_id text REFERENCES regions(id) ON DELETE CASCADE
            )"""
        )
        await seed_player_with_pools(conn, player_id="resident", class_="warrior", location_id="fixture_quay")
        await conn.execute("INSERT INTO player_region_probe VALUES ('resident', $1)", REGION)
        await assert_refusal(
            conn,
            content,
            tmp_path,
            monkeypatch,
            capsys,
            f"regions.json: {REGION}: deletion would cascade to player rows (1 player)",
            f"{REGION}: refused | players (1) [resident]",
        )
        await conn.execute("UPDATE player_region_probe SET player_id=NULL")
        await assert_refusal(
            conn,
            content,
            tmp_path,
            monkeypatch,
            capsys,
            f"regions.json: {REGION}: deletion would cascade to player rows (0 players)",
            f"{REGION}: refused | players (0)",
        )
        await conn.execute("DELETE FROM player_region_probe")
        await apply(fresh_migrated_db)
        assert await conn.fetchval("SELECT player_id FROM players") == "resident"
        assert not await conn.fetchval("SELECT EXISTS (SELECT FROM regions WHERE id=$1)", REGION)
    finally:
        await conn.close()


async def test_player_references_and_consignments_hold_rows(
    authored_release: Path,
    fresh_migrated_db: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    content = authored_release
    locations = read_catalog(content, "locations")
    place = dict(
        locations[0],
        id="fixture_removal_stop",
        exits={},
        retired={"successor": "fixture_road"},
        navigation="established_road",
        map_position=dict(locations[0]["map_position"], x=97),
    )
    write_catalog(content, "locations", [*locations, place])
    cultures = read_catalog(content, "cultures")
    culture = dict(cultures[0], id="fixture_removal_culture", tie_order=900)
    write_catalog(content, "cultures", [*cultures, culture])
    edit_plain_words(content, "removal", "culture")
    materials = read_catalog(content, "materials_catalog")
    material = dict(materials[0], id=MATERIAL)
    write_catalog(content, "materials_catalog", [*materials, material])
    quests = read_catalog(content, "quests")
    quest = dict(quests[-1], id="fixture_removal_quest", retired={})
    write_catalog(content, "quests", [*quests, quest])
    append_item(content)
    replace_row(content, "items", ITEM, retired={})
    merchant = "fixture_pip"
    replace_row(content, "npcs", merchant, retired={})
    await apply(fresh_migrated_db)
    omit(content, "items", ITEM)
    omit(content, "npcs", merchant)
    write_catalog(content, "locations", locations)
    write_catalog(content, "cultures", cultures)
    edit_plain_words(content, remove=("removal", "culture"))
    write_catalog(content, "materials_catalog", materials)
    write_catalog(content, "quests", quests)
    conn = await asyncpg.connect(fresh_migrated_db)
    try:
        await conn.execute(
            """INSERT INTO players (player_id, data) VALUES ('quester', '{}'), ('carrier', '{}'),
              ('traveler', '{"travel_state":{"destination":"fixture_removal_stop"}}'),
              ('rested', '{"last_rested_settlement_id":"fixture_removal_stop"}'),
              ('local', '{"culture":"fixture_removal_culture"}');
              INSERT INTO player_quests (player_id, quest_id, data)
              VALUES ('quester', 'fixture_removal_quest', '{}')"""
        )
        await db_mutations.add_inventory_item("carrier", material["id"], 1, tainted=False, conn=conn)
        # A session older than the retirement can still leave goods with the merchant.
        await conn.execute(
            """INSERT INTO merchant_state (npc_id, data) VALUES ($1, jsonb_build_object('consigned_items',
              jsonb_build_array(jsonb_build_object('item_id', $2::text, 'consignor_id', 'consignor'))))""",
            merchant,
            ITEM,
        )
        await assert_refusal(
            conn,
            content,
            tmp_path,
            monkeypatch,
            capsys,
            (f"locations.json: {place['id']}: still held (2 players)"),
            f"{place['id']}: refused | players (2) [rested, traveler]",
        )
        result = plan_command(tmp_path / "omission.json")
        assert f"{material['id']}: refused | players (1) [carrier]" in result.stdout
        assert f"{culture['id']}: refused | players (1) [local]" in result.stdout
        assert f"{quest['id']}: refused | players (1) [quester]" in result.stdout
        assert f"{merchant}: refused | players (1) [consignor]" in result.stdout
        assert f"{ITEM}: refused | players (1) [consignor]" in result.stdout
    finally:
        await conn.close()


async def test_history_survives_removal_and_next_session(
    authored_release: Path, fresh_migrated_db: str, livekit_server: dict[str, str], tmp_path: Path
) -> None:
    content = authored_release
    old, road, quay = "fixture_fallow", "fixture_road", "fixture_quay"
    merchant = "fixture_pip"
    removed_quest, retained_quest = "fixture_removed_choice", "fixture_retained_choice"
    active_quest = "fixture_lamp_rounds"
    quests = read_catalog(content, "quests")
    bell = next(quest for quest in quests if quest["id"] == "fixture_bell")
    decision = bell["stages"][2]
    write_catalog(
        content,
        "quests",
        [
            *quests,
            *(
                dict(
                    bell,
                    id=quest_id,
                    stages=[decision],
                    scene_graph=[],
                    global_hints={decision["id"]: bell["global_hints"][decision["id"]]},
                )
                for quest_id in (removed_quest, retained_quest)
            ),
        ],
    )
    replace_row(content, "npcs", merchant, schedule={"00:00-24:00": quay})
    states = read_catalog(content, "npc_state")
    write_catalog(content, "npc_state", [*states, dict(states[0], npc_id=merchant, location=quay, name="Pip")])
    await apply(fresh_migrated_db)
    player = "fixture_removal_history_player"
    await prepare_persisted_player(player, location=old)
    await db.close_all()
    await capture()
    await load_catalogs("agent")
    session = make_context(player, location_id=old).userdata
    command = game_tools(session, update_quest, move_player, query_merchant_inventory)
    await command("move_player", destination_id=road)
    await command("move_player", destination_id=quay)
    for quest_id in (removed_quest, retained_quest):
        await command("update_quest", quest_id=quest_id, new_stage_id=0)
        finished = await command("update_quest", quest_id=quest_id, new_stage_id=1, option_id="fixture_ring")
        assert finished["completed"]
    objective = (await command("update_quest", quest_id=active_quest, new_stage_id=0))["objective"]
    await command("query_merchant_inventory", npc_id=merchant)
    await db_mutations.set_npc_disposition(merchant, player, "friendly", "Remembered trade")
    assert merchant in {npc["npc_id"] for npc in await db_queries.get_targets_at_location(quay)}
    await db.close_all()

    conn = await asyncpg.connect(fresh_migrated_db)
    try:
        await db_mutations.add_inventory_item(player, "ward_stone", 1, tainted=False, conn=conn)
        await conn.execute(
            """UPDATE merchant_state SET data = data || jsonb_build_object('unreported_returns',
              jsonb_build_array(jsonb_build_object('item_id', 'ward_stone', 'consignor_id', $1::text,
                                                  'quantity', 1, 'consignment_id', 'returned_probe')))
              WHERE npc_id = $2""",
            player,
            merchant,
        )
        history = await snapshot(conn)
        assert old in {row["location_id"] for row in history["player_map_progress"]}
        retire_destination(content)
        replace_row(content, "quests", removed_quest, retired={})
        replace_row(content, "npcs", merchant, retired={})
        await apply(fresh_migrated_db)
        omit(content, "quests", removed_quest)
        omit(content, "locations", old)
        edit_plain_words(content, remove=("fallow",))
        omit(content, "npcs", merchant)
        write_catalog(content, "npc_state", states)
        latest = await apply(fresh_migrated_db)
        after = await snapshot(conn)
        for table in ("player_map_progress", "npc_dispositions", "player_quests", "player_inventory"):
            assert after[table] == history[table], table
        for table, key, identity in (
            ("quests", "id", removed_quest),
            ("locations", "id", old),
            ("npcs", "id", merchant),
            ("npc_state", "npc_id", merchant),
            ("merchant_state", "npc_id", merchant),
        ):
            assert all(row[key] != identity for row in after[table])
    finally:
        await conn.close()

    async with episode(livekit_server, tmp_path, player_id=player, initial_agent="ExplorationAgent") as run:
        assert db.pinned_content_release() == latest
        packet = run.packets("session_init")[-1]
        assert active_quest in {quest["quest_id"] for quest in packet["quests"]}
        assert removed_quest not in {quest["quest_id"] for quest in packet["quests"]}
        assert old not in {row["location_id"] for row in packet["map_locations"]}
        assert old not in {row["location_id"] for row in packet["map_progress"]}
        remembered_road = next(row for row in packet["map_progress"] if row["location_id"] == road)
        assert quay in remembered_road["connections"] and old not in remembered_road["connections"]
        choices = await destinations(player, quay)
        assert road in {row["id"] for row in choices}
        assert old not in {row["id"] for row in choices}
        assert merchant not in {npc["npc_id"] for npc in await db_queries.get_targets_at_location(quay)}
        run.stt.transcript = "What were we doing?"
        await run.command("query_info", {"kind": "location", "target_id": quay})
        assert run.instructed("speak these journal objectives in order")
        assert run.instructed(objective)
        assert run.instructed(f"REMEMBERED DECISION — {retained_quest}.fixture_bell_choice = fixture_ring")
        assert not run.instructed(f"REMEMBERED DECISION — {removed_quest}.")


@pytest.mark.parametrize("change", ["removed", "moved"])
async def test_release_preserves_an_open_guided_beat(
    authored_release, fresh_migrated_db, livekit_server, tmp_path, monkeypatch, capsys, change
):
    await apply(fresh_migrated_db)
    async with episode(livekit_server, tmp_path, preserve=True) as run:
        await run.command("set_creation_choice", {"category": "class", "value": "warrior"})
        await run.command("set_creation_choice", {"category": "name", "value": "Vale"})
        await run.command("finalize_character", {})
        await run.command("advance_guided_beat", {"companion_choice": "accept"})
        assert run.guided_agent.beat_id == "listen"
    await db.close_all()

    rows = read_catalog(authored_release, "scenes")
    guided = next(row["guided"] for row in rows if row["id"] == "fixture_opening")
    beats = guided["beats"]
    if change == "removed":
        beats.pop()
        reason = "held beat removed"
    else:
        beats.reverse()
        reason = "companion meeting changed relative to held beat"
    write_catalog(authored_release, "scenes", rows)
    diagnostic = f"guided scene fixture_opening/listen (open progress): {reason}"
    conn = await asyncpg.connect(fresh_migrated_db)
    try:
        await assert_refusal(conn, authored_release, tmp_path, monkeypatch, capsys, diagnostic, diagnostic)
    finally:
        await conn.close()
    async with episode(livekit_server, tmp_path, player_id=run.player_id, initial_agent="GuidedSceneAgent") as resumed:
        assert resumed.guided_agent.beat_id == "listen"
        assert resumed.session.userdata.companion is not None
