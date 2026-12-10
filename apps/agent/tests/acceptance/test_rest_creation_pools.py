"""Creation and legacy rows supply every pool required by their archetype."""

import json
import os
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from acceptance.first_episode_harness import episode, until
from acceptance.rest_walk import RestWalk
from sample_fixtures import make_context

import character_spells
import creation_tools
import db
import db_mutations
import db_queries
import event_types as E
import world_cultures
from archetypes import archetype_ids
from creation_rules import build_character_data
from creation_subset import ALLOWED_IDS
from creation_tools import finalize_character, set_creation_choice
from production_preflight import load_catalogs
from resource_costs import gate_pool
from rules_engine import attribute_modifier, calculate_max_pools
from session_data import CreationState

MIGRATION = Path(__file__).resolve().parents[4] / "scripts/migrations/063_player_resource_pools.sql"


def test_created_and_legacy_characters_can_recover_their_declared_pools(harness):
    async def check():
        walk = await RestWalk().setup(harness)
        await walk.solo()
        for archetype in archetype_ids():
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
            assert await walk.row(walk.player) == {
                **data,
                "hp": {**data["hp"], "effective_max": data["hp"]["max"]},
                "divine_favor": {**data["divine_favor"], "tier": None},
            }
            walk.events.clear()

    harness.run_sync(check())


@pytest.mark.parametrize(
    ("culture", "race", "class_id", "deity", "affinities"),
    [
        ("sunward_accord", "draethar", "warrior", "none", {}),
        ("drathian_clans", "human", "warrior", "veythar", {}),
        ("dawnsworn", "draethar", "druid", "orenthel", {}),
        ("aelindran_diaspora", "elari", "warrior", "veythar", {}),
        ("thornwardens", "elari", "warrior", "thyra", {}),
        ("keldaran_holds", "korath", "warrior", "veythar", {}),
        ("marsh_kindred", "vaelti", "warrior", "syrath", {}),
        ("tidecallers", "thessyn", "warrior", "nythera", {}),
        ("dawnsworn", "human", "warrior", "none", {"weight": 50}),
    ],
)
async def test_creation_starts_at_the_culture_row(
    livekit_server, reset_db_pool, tmp_path, monkeypatch, culture, race, class_id, deity, affinities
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
        json.dumps({"starting_location": start, **affinities}),
    )
    try:
        await world_cultures.load_cultures()
        rows = world_cultures.catalog.rows
        world_cultures.catalog.replace(dict(sorted(rows.items(), key=lambda entry: -entry[1]["tie_order"])))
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
            assert receipt["character"]["culture"] == culture.replace("_", " ").title()
            assert receipt["character"]["location"] == run.session.userdata.location_id == start
            await until(lambda: run.packets(E.SESSION_INIT))
            snapshot = run.packets(E.SESSION_INIT)[0]
            assert snapshot["character"]["location_id"] == snapshot["location"]["id"] == start
            if culture == "sunward_accord":
                assert map_position_in(snapshot, start)["label"] == "Guild Hall"
                await assert_reconnect_uses_latest_map_position(run, pool)

    finally:
        await pool.execute("UPDATE cultures SET data = $2::jsonb WHERE id = $1", culture, original)
        await world_cultures.load_cultures()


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


async def create_from_choices(race: str, archetype: str, *, player_id: str | None = None) -> dict:
    context = make_context(player_id=player_id or str(uuid4()))
    context.userdata.creation_state = CreationState()
    for category, value in (("race", race), ("class", archetype), ("deity", "none"), ("name", "Vale")):
        await set_creation_choice._func(context, category=category, value=value)
    _, response = await finalize_character._func(context)
    saved = await db_queries.get_player(context.userdata.player_id)
    assert saved is not None
    receipt = json.loads(response)
    assert receipt["character"]["location"] == saved["location_id"]
    assert receipt["character"]["ac"] == saved["ac"]
    # The catalog pins base character data. The REST projection has its own acceptance walk.
    saved["hp"].pop("effective_max")
    learned = await character_spells.get_known(context.userdata.player_id)
    assert datetime.fromisoformat(saved["divine_favor"].pop("last_served_at")).tzinfo is not None
    assert saved["divine_favor"].pop("tier") is None
    return {"player": saved, "receipt": receipt, "spells": sorted(learned, key=lambda row: row["spell_id"])}


async def test_persisted_creation_catalog(reset_db_pool, monkeypatch) -> None:
    monkeypatch.setattr(creation_tools, "generate_player_portrait", AsyncMock())
    await load_catalogs("agent")
    pool = await db.get_pool()
    races = await pool.fetch("SELECT id FROM racial_resonance_bonuses ORDER BY id")
    archetypes = await pool.fetch("SELECT id FROM archetypes ORDER BY id")
    monkeypatch.setitem(ALLOWED_IDS, "race", tuple(row["id"] for row in races))
    monkeypatch.setitem(ALLOWED_IDS, "class", tuple(row["id"] for row in archetypes))
    actual = {}
    for race in ALLOWED_IDS["race"]:
        for archetype in ALLOWED_IDS["class"]:
            actual[f"{race}/{archetype}"] = await create_from_choices(race, archetype)
    expected = json.loads((Path(__file__).parents[1] / "fixtures/creation_base_c4f46bc8.json").read_text())
    mismatches = {
        pair: {"expected": expected[pair], "actual": created}
        for pair, created in actual.items()
        if pair in expected and expected[pair] != created
    }
    assert actual.keys() & expected.keys()
    assert not mismatches


async def test_creation_reads_changed_kit_and_traits(reset_db_pool, monkeypatch) -> None:
    monkeypatch.setattr(creation_tools, "generate_player_portrait", AsyncMock())
    monkeypatch.setitem(ALLOWED_IDS, "class", ("skirmisher",))
    monkeypatch.setitem(ALLOWED_IDS, "race", ("thessyn",))
    pool = await db.get_pool()
    archetype = "skirmisher"
    race = "thessyn"
    armor = {"item_id": "hide_armor", "name": "Hide Armor", "ac_bonus": 12}
    before_class = await pool.fetchval("SELECT data FROM archetypes WHERE id = $1", archetype)
    before_race = await pool.fetchval("SELECT data FROM racial_resonance_bonuses WHERE id = $1", race)
    kit = json.loads(before_class)["starting_kit"]
    try:
        await pool.execute(
            "UPDATE archetypes SET data = data || $2::jsonb WHERE id = $1",
            archetype,
            json.dumps({"starting_kit": {**kit, "armor": armor}, "starting_gold": 22}),
        )
        await pool.execute(
            "UPDATE racial_resonance_bonuses SET data = data || $2::jsonb WHERE id = $1",
            race,
            json.dumps({"attribute_bonuses": {"dexterity": 3, "constitution": 4}, "class_primary_bonus": 2}),
        )
        await load_catalogs("agent")
        result = await create_from_choices(race, archetype)
        saved = result["player"]
        assert saved["equipment"]["armor"] == {"id": "hide_armor", "name": "Hide Armor", "ac_bonus": 12}
        assert saved["gold"] == 22
        assert saved["attributes"]["dexterity"] == 18
        assert saved["attributes"]["constitution"] == 18
        assert saved["ac"] == 14
        assert saved["hp"] == {"current": 16, "max": 16}
        assert saved["stamina"] == {"current": 13, "max": 13}
    finally:
        await pool.execute("UPDATE archetypes SET data = $2::jsonb WHERE id = $1", archetype, before_class)
        await pool.execute("UPDATE racial_resonance_bonuses SET data = $2::jsonb WHERE id = $1", race, before_race)
        await load_catalogs("agent")
