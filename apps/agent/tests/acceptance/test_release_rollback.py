"""Compose and apply stored catalog editions through the operator entry points."""

import asyncio
import json
from pathlib import Path

import asyncpg
import pytest
from acceptance._seed_snapshot import default_mode as default_mode
from acceptance.content_plan_state import catalog_lines, plan_command, read_catalog, release, write_catalog
from acceptance.first_episode_harness import episode, until
from acceptance.market_seed_cases import CHILD, PARENT
from acceptance.release_rollback_cli import rollback
from acceptance.release_rollback_world import (
    ANNEX,
    BEACON,
    DRAUGHT,
    LAMPS,
    QUAY,
    ROUND,
    STORE,
    add_place,
    add_round,
    append_row,
    author_rollback_world,
    catalog_row,
    durable_world,
    observe_world,
    short_lamps,
    state_with_schemas,
)
from acceptance.release_session_peer import ReleaseSession, release_session, tool
from acceptance.release_snapshot_fixtures import apply, replace_row
from acceptance.release_snapshot_fixtures import authored_release as authored_release
from acceptance.test_release_snapshot_locks import wait_for_release_gate

import db


async def test_compose_reads_receipts_after_the_old_schema_expires(
    authored_release: Path, fresh_migrated_db: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from content_release import read  # type: ignore[import-not-found]

    from session_cap import SESSION_CAP_SECONDS

    items = read_catalog(authored_release, "items")
    events = read_catalog(authored_release, "events")
    write_catalog(
        authored_release,
        "items",
        [{key: value for key, value in row.items() if key != "economic_tags"} for row in items],
    )
    write_catalog(authored_release, "events", [row for row in events if row["type"] != "economic"])
    first = await apply(fresh_migrated_db)
    conn = await asyncpg.connect(fresh_migrated_db)
    try:
        second = await apply(fresh_migrated_db)
        await conn.execute(
            "UPDATE content_releases SET applied_at = clock_timestamp() - make_interval(secs => $2) WHERE id=$1",
            second,
            SESSION_CAP_SECONDS + 1,
        )
        spear = replace_row(authored_release, "items", "spear_common", name="Latest spear")
        voice = read_catalog(authored_release, "voice_registry")
        voice.append(
            {
                **voice[0],
                "character_id": "ROLLBACK_NEW_VOICE",
                "voice_id": "ROLLBACK_NEW_VOICE",
                "inworld_voice": "Alaric",
            }
        )
        write_catalog(authored_release, "voice_registry", voice)
        write_catalog(authored_release, "items", items)
        write_catalog(authored_release, "events", events)
        third = await apply(fresh_migrated_db)
        assert await conn.fetchval("SELECT to_regnamespace(public.content_release_schema($1)) IS NULL", first)
        replace_row(authored_release, "items", spear["id"], name="Unpublished spear")
        path = tmp_path / "rollback.json"
        result = rollback(first, path)
        assert result.returncode == 0, result.stderr
        artifact = read(path)
        stored = await conn.fetchrow("SELECT version, catalogs FROM content_releases WHERE id=$1", first)
        assert artifact.version == stored["version"] + "+rollback"
        assert artifact.composed_against == third
        old = json.loads(stored["catalogs"])
        current = json.loads(await conn.fetchval("SELECT catalogs FROM content_releases WHERE id=$1", third))
        assert all("economic_tags" not in row for row in old["items.json"])
        assert any(row.get("economic_tags") for row in current["items.json"])
        assert all(row["type"] != "economic" for row in old["events.json"])
        live = {row["id"]: row for row in current["events.json"]}
        assert "retired" not in live[PARENT] and "retired" not in live[CHILD]
        assert live[CHILD]["market"]["during"] == PARENT
        assert artifact.catalogs["items.json"] == old["items.json"]
        assert artifact.catalogs["voice_registry.json"][-1]["character_id"] == "ROLLBACK_NEW_VOICE"
        assert "ROLLBACK_NEW_VOICE" in result.stdout

        original = path.read_bytes()
        absent = rollback(third + 1, path)
        assert absent.returncode == 1
        assert f"content release {third + 1}: receipt does not exist" in absent.stderr
        for release_id in (first, third):
            catalogs = await conn.fetchval("SELECT catalogs FROM content_releases WHERE id=$1", release_id)
            await conn.execute("UPDATE content_releases SET catalogs=NULL WHERE id=$1", release_id)
            missing = rollback(first, path)
            assert missing.returncode == 1
            assert f"content release {release_id}: no stored catalogs" in missing.stderr
            tampered = json.loads(catalogs)
            tampered["items.json"][0]["name"] += " tampered"
            await conn.execute("UPDATE content_releases SET catalogs=$2 WHERE id=$1", release_id, json.dumps(tampered))
            corrupt = rollback(first, path)
            assert corrupt.returncode == 1
            assert f"content release {release_id}: content release hash mismatch" in corrupt.stderr
            await conn.execute("UPDATE content_releases SET catalogs=$2 WHERE id=$1", release_id, catalogs)
        assert path.read_bytes() == original

        restored = await admit_rollback(path, fresh_migrated_db, monkeypatch)
        schema = await conn.fetchval("SELECT public.content_release_schema($1)", restored)
        for namespace in ("public", schema):
            restored_events = {
                row["id"]: json.loads(row["data"])
                for row in await conn.fetch(f'SELECT id, data FROM "{namespace}".events')
            }
            assert restored_events[PARENT].get("retired") == {}
            assert restored_events[CHILD].get("retired") == {}
            assert restored_events[CHILD]["market"]["during"] == PARENT
            assert "retired" not in restored_events["fixture_bell_event"]
            assert not await conn.fetchval(
                f"SELECT EXISTS (SELECT FROM \"{namespace}\".items WHERE data ? 'economic_tags')"
            )
    finally:
        await conn.close()


async def admit_rollback(path: Path, dsn: str, monkeypatch: pytest.MonkeyPatch) -> int:
    monkeypatch.setenv("CONTENT_RELEASE", str(path))
    try:
        return await apply(dsn)
    finally:
        monkeypatch.delenv("CONTENT_RELEASE")


def assert_composed(first: int, path: Path, *successors: str) -> str:
    result = rollback(first, path, *successors)
    assert result.returncode == 0, result.stderr
    return result.stdout


async def test_location_dependency_keeps_place_and_return_exit(
    authored_release: Path,
    fresh_migrated_db: str,
    livekit_server: dict[str, str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first = await apply(fresh_migrated_db)
    add_place(authored_release, connected=True)
    node = catalog_row(authored_release, "gathering_nodes", "fixture_path_brush")
    append_row(authored_release, "gathering_nodes", {**node, "id": "rollback_brush", "location_id": ANNEX})
    quest = catalog_row(authored_release, "quests", "fixture_beacon_watch")
    stage = quest["stages"][0]
    stage["completion_conditions"]["location"] = ANNEX
    replace_row(authored_release, "npcs", quest["giver"], schedule={"00:00-24:00": ANNEX})
    append_row(authored_release, "quests", {**quest, "id": BEACON})
    await apply(fresh_migrated_db)
    async with release_session(livekit_server, tmp_path, "annex-before", location=ANNEX, preserve=True) as (
        peer,
        player,
    ):
        assert (await tool(peer, "update_quest", quest_id=BEACON, new_stage_id=0))["new_stage"] == 0
        await peer.request("end")

    path = tmp_path / "rollback.json"
    details = assert_composed(first, path, f"{ANNEX}={QUAY}")
    assert f"Kept locations/{ANNEX}" in details and f"quests/{BEACON} needs it live" in details
    assert f"Kept locations/{QUAY}" in details and f"locations/{ANNEX} needs its return exit" in details
    assert f"Successor for locations/{ANNEX} is not needed" in details
    rollback_id = await admit_rollback(path, fresh_migrated_db, monkeypatch)
    await db.close_all()
    async with episode(
        livekit_server, tmp_path, player_id=player["player_id"], preserve=True, initial_agent="ExplorationAgent"
    ) as run:
        assert run.session.userdata.versions.content_release_id == rollback_id
        assert run.packets("session_init")[-1]["location"]["name"] == "Bell Annex"
        await until(lambda: run.instructed("Call enter_location"))
        assert not run.instructed("no longer reachable")
        assert run.session.userdata.location_id == ANNEX
    async with observe_world(fresh_migrated_db) as conn:
        assert (
            await conn.fetchval("SELECT data->>'location_id' FROM players WHERE player_id=$1", player["player_id"])
            == ANNEX
        )
        assert (
            await conn.fetchval("SELECT data->>'location_id' FROM gathering_nodes WHERE id='rollback_brush'") == ANNEX
        )
        assert (
            await conn.fetchval("SELECT data->'exits'->'annex'->>'destination' FROM locations WHERE id=$1", QUAY)
            == ANNEX
        )


async def test_seed_rechecks_player_progress_after_compose(
    authored_release: Path,
    fresh_migrated_db: str,
    livekit_server: dict[str, str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    quest = short_lamps(authored_release)
    first = await apply(fresh_migrated_db)
    add_round(authored_release, quest)
    await apply(fresh_migrated_db)
    async with release_session(livekit_server, tmp_path, "start-lamps", location=QUAY, preserve=True) as (peer, player):
        assert (await tool(peer, "update_quest", quest_id=LAMPS, new_stage_id=0))["new_stage"] == 0
        await peer.request("end")

    path = tmp_path / "rollback.json"
    assert_composed(first, path)
    assert ROUND not in path.read_text()

    async with release_session(
        livekit_server, tmp_path, "advance-lamps", location=QUAY, preserve=True, player_id=player["player_id"]
    ) as (peer, _):
        assert (await tool(peer, "update_quest", quest_id=LAMPS, new_stage_id=1))["objective"] == "Trim the spare wick."
        await peer.request("end")

    async with observe_world(fresh_migrated_db) as conn:
        before = await state_with_schemas(conn)
        with pytest.raises(SystemExit) as refusal:
            await admit_rollback(path, fresh_migrated_db, monkeypatch)
        assert refusal.value.code == 1
        assert f"quest stage edit refusal: {LAMPS}/{ROUND}: removed (1 player)" in capsys.readouterr().out
        assert await state_with_schemas(conn) == before
    assert f"Kept quests/{LAMPS}" in assert_composed(first, path)
    await admit_rollback(path, fresh_migrated_db, monkeypatch)
    async with release_session(
        livekit_server, tmp_path, "finish-lamps", location=QUAY, preserve=True, player_id=player["player_id"]
    ) as (peer, _):
        await tool(peer, "update_quest", quest_id=LAMPS, new_stage_id=2)
        result = await tool(peer, "update_quest", quest_id=LAMPS, new_stage_id=3)
        assert result["completed"]
        assert {"type": "item", "item_id": "rope_hemp", "quantity": 2} in result["rewards_applied"]


@pytest.mark.parametrize("held_by", ["completed-choice", "live-session"])
async def test_rollback_keeps_a_choice_that_can_still_be_used(
    authored_release: Path,
    fresh_migrated_db: str,
    livekit_server: dict[str, str],
    tmp_path: Path,
    held_by: str,
) -> None:
    quest = catalog_row(authored_release, "quests", "fixture_bell")
    stages = quest["stages"]
    choice = stages[-1]["completion_conditions"]
    extra = "rollback_bell_choice"
    first = await apply(fresh_migrated_db)
    choice["options"][extra] = {"description": "Hang the bell on the post.", "effects": []}
    replace_row(authored_release, "quests", "fixture_bell", stages=stages)
    await apply(fresh_migrated_db)

    path = tmp_path / "rollback.json"
    async with release_session(livekit_server, tmp_path, held_by, location=QUAY, preserve=True) as (peer, _):
        if held_by == "completed-choice":
            for index in range(3):
                await tool(peer, "update_quest", quest_id="fixture_bell", new_stage_id=index)
            result = await tool(peer, "update_quest", quest_id="fixture_bell", new_stage_id=3, option_id=extra)
            assert result["completed"]
            await peer.request("end")
            reason = "missing remembered decision"
        else:
            reason = "live DM session"
        output = assert_composed(first, path)
        assert "Kept quests/fixture_bell" in output and reason in output and extra in output


async def test_stale_base_refuses_preview_and_apply_even_behind_release_gate(
    authored_release: Path,
    fresh_migrated_db: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from content_release import build  # type: ignore[import-not-found]
    from release_snapshot import record  # type: ignore[import-not-found]

    first = await apply(fresh_migrated_db)
    replace_row(authored_release, "items", "spear_common", name="New spear")
    second = await apply(fresh_migrated_db)
    path = tmp_path / "rollback.json"
    assert_composed(first, path)
    stale = path.read_bytes()

    voices = read_catalog(authored_release, "voice_registry")
    write_catalog(
        authored_release,
        "voice_registry",
        [
            *voices,
            {
                **voices[0],
                "character_id": "ROLLBACK_LATE_VOICE",
                "voice_id": "ROLLBACK_LATE_VOICE",
                "inworld_voice": "Alex",
            },
        ],
    )
    third = await apply(fresh_migrated_db)
    diagnostic = f"Rollback was composed against content release {second}, but the newest content release is {third}"
    report = plan_command(path)
    assert report.returncode == 0, report.stderr
    assert diagnostic in report.stdout

    async with observe_world(fresh_migrated_db) as conn:
        before = await state_with_schemas(conn)
        with pytest.raises(SystemExit) as refusal:
            await admit_rollback(path, fresh_migrated_db, monkeypatch)
        assert refusal.value.code == 1
        assert diagnostic in capsys.readouterr().out
        assert await state_with_schemas(conn) == before

        assert "ROLLBACK_LATE_VOICE" in assert_composed(first, path)
        assert "ROLLBACK_LATE_VOICE" in path.read_text()
        assert path.read_bytes() != stale
        same_catalogs = build(authored_release.parent, "same latest catalogs")
        assert await conn.fetchval("SELECT hash FROM content_releases WHERE id=$1", third) == same_catalogs.hash
        async with asyncio.TaskGroup() as group:
            async with conn.transaction():
                await conn.execute("SELECT public.content_release_gate(true)")
                await record(conn, same_catalogs, "rollback-race")
                fourth = await conn.fetchval("SELECT max(id) FROM content_releases")

                async def refused_seed() -> None:
                    with pytest.raises(SystemExit) as queued:
                        await admit_rollback(path, fresh_migrated_db, monkeypatch)
                    assert queued.value.code == 1

                group.create_task(refused_seed())
                await wait_for_release_gate(conn)
                winning = await state_with_schemas(conn)
        assert f"composed against content release {third}, but the newest content release is {fourth}" in (
            capsys.readouterr().out
        )
        assert await state_with_schemas(conn) == winning


async def buy_draught(peer: ReleaseSession) -> None:
    args = {"npc_id": "fixture_ebb", "item_id": DRAUGHT, "quantity": 1}
    quote = await peer.request("trade", name="purchase_item", arguments={**args, "offer_id": ""})
    assert quote["status"] == "offer", quote
    bought = await peer.request("trade", name="purchase_item", arguments={**args, "offer_id": quote["offer_id"]})
    assert bought["status"] == "purchased", bought


async def test_rollback_preserves_the_world_and_replays_the_original_release(
    authored_release: Path,
    fresh_migrated_db: str,
    livekit_server: dict[str, str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from content_release import read  # type: ignore[import-not-found]

    import agent
    from db_mutations_gathering import deplete_node_quantity

    lamps = short_lamps(authored_release)
    guide_a = catalog_row(authored_release, "npcs", "fixture_guide")["knowledge"]["free"]
    spear_a = catalog_row(authored_release, "items", "spear_common")["name"]
    first = await apply(fresh_migrated_db)
    author_rollback_world(authored_release, lamps)
    original = release(authored_release, tmp_path / "edition-b.json")
    second = await admit_rollback(original, fresh_migrated_db, monkeypatch)
    async with release_session(livekit_server, tmp_path, "old-shop", location=QUAY, preserve=True) as (holder, buyer):
        await tool(holder, "update_quest", quest_id=LAMPS, new_stage_id=0)
        assert (await tool(holder, "move_player", destination_id=STORE))["moved"]
        await buy_draught(holder)
        assert (await tool(holder, "update_quest", quest_id=LAMPS, new_stage_id=1))[
            "objective"
        ] == "Trim the spare wick."
        await holder.request("end")
    async with release_session(livekit_server, tmp_path, "old-annex", location=QUAY, preserve=True) as (
        owner,
        visitor,
    ):
        await tool(owner, "update_quest", quest_id=BEACON, new_stage_id=0)
        assert (await tool(owner, "move_player", destination_id=ANNEX))["moved"]
        await owner.request("end")

    path = tmp_path / "rollback.json"
    async with release_session(livekit_server, tmp_path, "stays-pinned", location=STORE) as (pinned, session):
        async with observe_world(fresh_migrated_db) as conn:
            await deplete_node_quantity("fixture_path_brush", 1, conn=conn)
            await conn.execute("""UPDATE npc_state SET data=data || '{"location": "fixture_path"}'::jsonb""")
            await conn.execute(
                """UPDATE players SET data=jsonb_set(data, '{hp,current}', '5') WHERE player_id=$1""",
                buyer["player_id"],
            )
            await conn.execute(
                "INSERT INTO player_map_progress(player_id, location_id, data) VALUES ($1, $2, '{\"connections\": []}')",
                buyer["player_id"],
                ANNEX,
            )
            before = await state_with_schemas(conn)
            refusal = rollback(first, path)
            assert refusal.returncode == 1 and f"Missing --successor for {ANNEX} (1 player)" in refusal.stderr
            assert not path.exists()

            details = assert_composed(first, path, f"{ANNEX}={QUAY}")
            assert "Kept npcs/rollback_keeper" in details and f"quests/{BEACON} needs it live" in details
            artifact = read(path)
            assert artifact.composed_against == second
            report = plan_command(path)
            assert report.returncode == 0, report.stderr
            assert "would refuse" not in report.stdout
            planned = catalog_lines(report.stdout)
            assert planned["locations"][ANNEX] == "retired [retired]"
            assert planned["quests"][BEACON] == "retired [retired]"
            assert planned["items"][DRAUGHT] == "retired [retired]"
            assert await state_with_schemas(conn) == before
            durable = await durable_world(conn)
            rollback_id = await admit_rollback(path, fresh_migrated_db, monkeypatch)
            assert await durable_world(conn) == durable
            assert await pinned.request("reconnect") == second
            inventory = await tool(pinned, "query_info", kind="inventory")
            assert any(row["name"] == "Spear of B" for row in inventory["items"])
            await pinned.request("end")
            summary = await conn.fetchrow(
                "SELECT content_release_id, content_release_end_id FROM session_summaries WHERE session_id=$1",
                session["session_id"],
            )
            assert summary is not None and tuple(summary) == (second, rollback_id)

    async with release_session(
        livekit_server, tmp_path, "rollback-store", location=STORE, player_id=buyer["player_id"], preserve=True
    ) as (holder, resumed):
        assert resumed["release_id"] == rollback_id
        assert (await tool(holder, "query_info", kind="npc", target_id="fixture_guide"))["knowledge"] == guide_a
        inventory = await tool(holder, "query_info", kind="inventory")
        assert any(row["name"] == spear_a for row in inventory["items"])
        assert (await tool(holder, "activate", id=f"consume:{DRAUGHT}"))["healing_results"][0]["healed"] > 0
        await tool(holder, "update_quest", quest_id=LAMPS, new_stage_id=2)
        finished = await tool(holder, "update_quest", quest_id=LAMPS, new_stage_id=3)
        assert finished["completed"]
        assert {"type": "item", "item_id": "rope_hemp", "quantity": 2} in finished["rewards_applied"]
        assert (await tool(holder, "move_player", destination_id=QUAY))["moved"]
        safe = await tool(holder, "update_quest", quest_id="fixture_beacon_watch", new_stage_id=0)
        assert safe["objective"] == "Report to the quay."
        await holder.request("end")

    async with release_session(livekit_server, tmp_path, "rollback-customer", location=STORE) as (stranger, _):
        refused_item = await stranger.request(
            "trade", name="purchase_item", arguments={"npc_id": "fixture_ebb", "item_id": DRAUGHT, "quantity": 1}
        )
        assert refused_item["reason"] == "retired_item"

    greetings = []
    deliver = agent.deliver_speech

    async def capture_greeting(session, **kwargs):
        if "greeting" in kwargs["description"]:
            greetings.append(kwargs["instructions"])
        return await deliver(session, **kwargs)

    monkeypatch.setattr(agent, "deliver_speech", capture_greeting)
    await db.close_all()
    async with episode(
        livekit_server, tmp_path, player_id=visitor["player_id"], preserve=True, initial_agent="ExplorationAgent"
    ) as run:
        assert run.packets("session_init")[-1]["location"]["name"] == "Spindle Quay"
        assert run.session.userdata.location_id == QUAY
        assert any(
            all(phrase in line for phrase in ("Bell Annex", "Spindle Quay", "no longer reachable"))
            for line in greetings
        )
        for stage in (1, 2):
            finished = await run.command("update_quest", {"quest_id": BEACON, "new_stage_id": stage})
        assert finished["completed"]
        assert {"type": "item", "item_id": "rollback_token", "quantity": 1} in finished["rewards_applied"]
    await db.close_all()

    async with observe_world(fresh_migrated_db) as conn:
        assert (
            await conn.fetchval("SELECT data->>'location_id' FROM players WHERE player_id=$1", visitor["player_id"])
            == QUAY
        )
        for player, item, count in ((buyer, "rope_hemp", 2), (visitor, "rollback_token", 1)):
            assert (
                await conn.fetchval(
                    "SELECT (data->>'quantity')::int FROM player_inventory WHERE player_id=$1 AND item_id=$2",
                    player["player_id"],
                    item,
                )
                == count
            )
    replayed = await admit_rollback(original, fresh_migrated_db, monkeypatch)
    async with release_session(livekit_server, tmp_path, "replayed-store", location=STORE) as (new_b, admission):
        assert admission["release_id"] == replayed
        await buy_draught(new_b)
        assert (await tool(new_b, "move_player", destination_id=QUAY))["moved"]
        assert (await tool(new_b, "update_quest", quest_id=BEACON, new_stage_id=0))["new_stage"] == 0
