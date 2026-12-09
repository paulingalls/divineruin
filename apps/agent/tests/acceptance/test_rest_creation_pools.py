"""Creation and legacy rows supply every pool required by their archetype."""

import json
import os
from datetime import UTC, datetime
from pathlib import Path

import pytest
from acceptance.first_episode_harness import episode, until
from acceptance.rest_walk import RestWalk

import db
import db_mutations
import db_queries
import event_types as E
import world_cultures
from creation_classes import CLASSES
from creation_rules import build_character_data
from creation_subset import ALLOWED_IDS
from resource_costs import gate_pool
from rules_engine import attribute_modifier, calculate_max_pools

MIGRATION = Path(__file__).resolve().parents[4] / "scripts/migrations/063_player_resource_pools.sql"


def test_created_and_legacy_characters_can_recover_their_declared_pools(harness):
    async def check():
        walk = await RestWalk().setup(harness)
        await walk.solo()
        assert len(CLASSES) == 18
        for archetype in CLASSES:
            data = build_character_data(
                "Rest Tester", "human", archetype, None, "", created_at=datetime(2026, 11, 15, tzinfo=UTC)
            )
            data["location_id"] = walk.sd.location_id
            maxima = calculate_max_pools(
                archetype, data["level"], {key: attribute_modifier(value) for key, value in data["attributes"].items()}
            )
            for key in ("stamina", "focus"):
                maximum = getattr(maxima, key)
                if maximum is None:
                    assert key not in data
                else:
                    assert data[key] == {"current": maximum, "max": maximum}
                    data[key]["current"] = 0
            await db_mutations.create_player(walk.player, None, data)
            receipt = await walk.command("long")
            assert not receipt.is_error, receipt.output
            row = await walk.row(walk.player)
            for key in ("stamina", "focus"):
                maximum = getattr(maxima, key)
                if maximum is None:
                    assert key not in row
                else:
                    assert row[key] == {"current": maximum, "max": maximum}
                    gate_pool(row, key, 1, label="post-rest action")
            legacy = {key: value for key, value in data.items() if key not in ("stamina", "focus")}
            legacy["level"] = 7
            legacy["attributes"] = {key: 7 for key in legacy["attributes"]}
            legacy_maxima = calculate_max_pools(archetype, 7, {key: -2 for key in legacy["attributes"]})
            await walk.pool.execute(
                "UPDATE players SET data=$2::jsonb WHERE player_id=$1", walk.player, json.dumps(legacy)
            )
            before = await walk.row(walk.player)
            receipt = await walk.command("long")
            assert receipt.is_error
            assert await walk.row(walk.player) == before
            await walk.pool.execute(MIGRATION.read_text())
            repaired = await walk.row(walk.player)
            for key in ("stamina", "focus"):
                maximum = getattr(legacy_maxima, key)
                if maximum is not None:
                    assert repaired[key] == {"current": maximum, "max": maximum}
                else:
                    assert key not in repaired
            # Existing spent pools must survive replay of the backfill.
            await db_mutations.create_player(walk.player, None, data)
            await walk.pool.execute(MIGRATION.read_text())
            assert await walk.row(walk.player) == data
            walk.events.clear()

    harness.run_sync(check())


@pytest.mark.parametrize(
    ("culture", "race", "class_id", "deity"),
    [
        ("sunward_accord", "draethar", "warrior", "none"),
        ("drathian_clans", "draethar", "warrior", "veythar"),
        ("dawnsworn", "draethar", "druid", "orenthel"),
        ("aelindran_diaspora", "elari", "warrior", "veythar"),
        ("thornwardens", "elari", "warrior", "thyra"),
        ("keldaran_holds", "korath", "warrior", "veythar"),
        ("marsh_kindred", "vaelti", "warrior", "syrath"),
        ("tidecallers", "thessyn", "warrior", "nythera"),
    ],
)
async def test_creation_starts_at_the_culture_row(
    livekit_server, reset_db_pool, tmp_path, monkeypatch, culture, race, class_id, deity
):
    # Exercise the full culture catalog while the first-share UI offers a smaller roster.
    monkeypatch.setitem(ALLOWED_IDS, "race", tuple(dict.fromkeys((*ALLOWED_IDS["race"], race))))
    monkeypatch.setitem(ALLOWED_IDS, "class", tuple(dict.fromkeys((*ALLOWED_IDS["class"], class_id))))
    start = "accord_guild_hall"
    pool = await db.get_pool()
    original = await pool.fetchval("SELECT data FROM cultures WHERE id = $1", culture)
    await pool.execute(
        "UPDATE cultures SET data = data || $2::jsonb WHERE id = $1",
        culture,
        json.dumps({"starting_location": start}),
    )
    try:
        await world_cultures.load_cultures()
        async with episode(livekit_server, tmp_path) as run:
            run.model.commands.extend(
                ("set_creation_choice", {"category": category, "value": value})
                for category, value in (("race", race), ("class", class_id), ("deity", deity), ("name", "Vale"))
            )
            await run.session.run(user_input="Create Vale with these choices.")
            receipts = list(run.model.receipts.values())
            assert len(receipts) == 4
            assert all(not row.is_error for row in receipts), [row.output for row in receipts]
            run.model.commands.append(("finalize_character", {}))
            await run.session.run(user_input="Finalize the character.")
            finalized = list(run.model.receipts.values())[-1]
            assert finalized.name == "finalize_character" and not finalized.is_error, finalized.output
            receipt = json.loads(finalized.output)
            saved = await db_queries.get_player(run.player_id)
            assert saved is not None
            assert (saved["culture"], saved["location_id"]) == (culture, start)
            assert receipt["character"]["location"] == run.session.userdata.location_id == start
            await until(lambda: run.packets(E.SESSION_INIT))
            snapshot = run.packets(E.SESSION_INIT)[0]
            assert snapshot["character"]["location_id"] == snapshot["location"]["id"] == start
            if culture == "sunward_accord":
                assert map_position_in(snapshot, start)["label"] == "Guild Hall"
                await assert_reconnect_uses_latest_map_position(run, pool)

    finally:
        await pool.execute("UPDATE cultures SET data = $2::jsonb WHERE id = $1", culture, original)


def map_position_in(packet: dict, location_id: str) -> dict:
    return next(row for row in packet["map_locations"] if row["location_id"] == location_id)


async def assert_reconnect_uses_latest_map_position(run, pool) -> None:
    neighbor = "accord_market_square"
    first = run.packets(E.SESSION_INIT)[0]
    position = map_position_in(first, neighbor)
    assert all(row["location_id"] != neighbor for row in first["map_progress"])
    original = await pool.fetchval("SELECT data FROM locations WHERE id = $1", neighbor)
    changed = {key: value for key, value in position.items() if key != "location_id"}
    changed["x"] = 699
    cache_key = os.environ.get("CONTENT_CACHE_PREFIX", "") + "locations:all"
    redis = await db.get_redis()
    await pool.execute(
        "UPDATE locations SET data = jsonb_set(data, '{map_position}', $2::jsonb) WHERE id = $1",
        neighbor,
        json.dumps(changed),
    )
    await redis.delete(cache_key)
    try:
        snapshots = len(run.packets(E.SESSION_INIT))
        await run.reconnect()
        await until(lambda: len(run.packets(E.SESSION_INIT)) > snapshots)
        restored = run.packets(E.SESSION_INIT)[-1]
        assert map_position_in(restored, neighbor) == {"location_id": neighbor, **changed}
    finally:
        await pool.execute("UPDATE locations SET data = $2::jsonb WHERE id = $1", neighbor, original)
        await redis.delete(cache_key)
