import asyncio
import json
import re
import uuid

import asyncpg
import pytest
from acceptance.test_creature_catalog import seed_content
from pack_files import pack_file, scratch_pack

pytestmark = pytest.mark.shipped_pack_pending


async def row_counts(dsn):
    conn = await asyncpg.connect(dsn)
    try:
        tables = set(seed_content.TABLE_MAP.values()) | {"player_map_progress"}
        return {table: await conn.fetchval(f"SELECT count(*) FROM {table}") for table in tables}
    finally:
        await conn.close()


@pytest.mark.parametrize(
    "kind",
    [
        "creature",
        "unbound_pack_file",
        "prompt_world",
        "gathering_node",
        "location_terrain",
        "production",
        "ambience",
        "recipe_material",
        "training_first_half",
        "training_second_half",
        "voice_provider_collision",
    ],
)
def test_invalid_content_rolls_back_every_table(fresh_migrated_db, tmp_path, monkeypatch, capsys, kind):
    pack = scratch_pack(tmp_path, monkeypatch)
    monkeypatch.setenv("DATABASE_URL", fresh_migrated_db)
    if kind == "production":
        monkeypatch.setenv("SEED_PRODUCTION", "1")
    if kind == "creature":
        path = pack / "creatures.json"
        rows = json.loads(path.read_text())
        rows[0]["level"] = "8"
        path.write_text(json.dumps(rows))
        expected = "hollow_shadeling: /level:"
    elif kind == "voice_provider_collision":
        seed = seed_content.seed

        async def corrupt_seeded_voice(connection: asyncpg.Connection, **kwargs) -> dict[str, int]:
            counts = await seed(connection, **kwargs)
            await connection.execute(
                """UPDATE voice_registry
                   SET data = jsonb_set(data, '{inworld_voice}', (
                       SELECT data->'inworld_voice' FROM voice_registry WHERE character_id = 'DM_NARRATOR'
                   ))
                   WHERE character_id = 'GUILDMASTER_TORIN'"""
            )
            return counts

        monkeypatch.setattr(seed_content, "seed", corrupt_seeded_voice)
        expected = "voice_registry.json: GUILDMASTER_TORIN: /inworld_voice:"
    elif kind == "prompt_world":
        path = pack / "prompt_world.json"
        row = json.loads(path.read_text())
        del row["title"]
        path.write_text(json.dumps(row))
        expected = "prompt_world.json: prompt_world: /title: required property is missing"
    elif kind == "unbound_pack_file":
        (pack / "schema_probe.json").write_text(json.dumps([{"id": "probe"}]))
        expected = "unbound: schema_probe.json"
    elif kind == "ambience":
        path = pack / "locations.json"
        rows = json.loads(path.read_text())
        rows[0]["ambient_sounds"] = "missing_seed_ambience"
        path.write_text(json.dumps(rows))
        expected = f"{rows[0]['id']}: ambient_sounds: unknown soundscape"
    elif kind == "recipe_material":
        path = pack / "recipes.json"
        rows = json.loads(path.read_text())
        rows[0]["materials"][0]["material_id"] = "missing_material"
        path.write_text(json.dumps(rows))
        expected = f"recipes.json: {rows[0]['id']}: /materials/0/material_id: unknown materials_catalog reference"
    elif kind.startswith("training_"):
        path = pack / "training_activity_types.json"
        rows = json.loads(path.read_text())
        half = kind.removeprefix("training_").removesuffix("_half")
        row = next(row for row in rows if row["id"] == "technique_base")
        row[f"{half}_half_min_seconds"] = row[f"{half}_half_max_seconds"] + 1
        path.write_text(json.dumps(rows))
        expected = "training_activity_types[technique_base] minimum duration exceeds maximum"
    elif kind == "location_terrain":
        path = pack / "locations.json"
        rows = json.loads(path.read_text())
        invalid_rows = [row for row in rows if row["region_type"] == "city"][:5]
        invalid_rows[0].pop("terrain", None)
        for row, value in zip(invalid_rows[1:], ["unknown_terrain", "mountain", None, 42], strict=True):
            row["terrain"] = value
        path.write_text(json.dumps(rows))
        expected = invalid_rows[0]["id"]
    else:
        path = pack / "gathering_nodes.json"
        rows = json.loads(path.read_text())
        rows[0]["location_id"] = "missing_location"
        path.write_text(json.dumps(rows))
        expected = "unknown location_id 'missing_location'"
    with pytest.raises(SystemExit) as exit_info:
        asyncio.run(seed_content.main())
    assert exit_info.value.code == 1
    output = capsys.readouterr().out
    assert expected in output
    if kind == "location_terrain":
        for row, fragments in zip(
            invalid_rows,
            [
                ("/terrain", "required property"),
                ("unknown_terrain",),
                ("mountain", "city", "wilderness"),
                ("terrain", "None"),
                ("terrain", "42"),
            ],
            strict=True,
        ):
            diagnostic = next(
                line for line in output.splitlines() if row["id"] in line and all(part in line for part in fragments)
            )
            assert diagnostic
    assert all(count == 0 for count in asyncio.run(row_counts(fresh_migrated_db)).values())


@pytest.mark.parametrize(
    "table, source, patch, omit, diagnostic",
    [
        (
            "locations",
            "accord_market_square",
            '{"exits":{"east":{"destination":"missing_persisted_location"}}}',
            "",
            "exits.east.destination: unknown destination 'missing_persisted_location'",
        ),
        (
            "scenes",
            "scene_lost_scout",
            "{}",
            "instructions",
            "/instructions: required property is missing",
        ),
    ],
)
def test_reseed_rolls_back_on_invalid_persisted_row(
    fresh_migrated_db, monkeypatch, capsys, table, source, patch, omit, diagnostic
):
    monkeypatch.setenv("DATABASE_URL", fresh_migrated_db)
    asyncio.run(seed_content.main())
    before = asyncio.run(
        rows(
            fresh_migrated_db,
            f"""
            INSERT INTO {table} (id, data)
            SELECT 'persisted_orphan', (data || '{patch}'::jsonb) - '{omit}' || '{{"id":"persisted_orphan"}}'
            FROM {table} WHERE id = '{source}';
            UPDATE locations SET data = data || '{{"description":"before reseed"}}'
            WHERE id = 'accord_market_square';
            """,
        )
    )
    assert any(row["id"] == "persisted_orphan" for row in before[table])
    with pytest.raises(SystemExit) as refusal:
        asyncio.run(seed_content.main())
    assert refusal.value.code == 1
    assert f"{table}.json: persisted_orphan: {diagnostic}" in capsys.readouterr().out
    assert asyncio.run(rows(fresh_migrated_db)) == before


def test_reseed_rolls_back_when_typescript_refuses_persisted_pool(fresh_migrated_db, monkeypatch, capfd):
    monkeypatch.setenv("DATABASE_URL", fresh_migrated_db)
    asyncio.run(seed_content.main())
    before = asyncio.run(
        rows(
            fresh_migrated_db,
            """
            INSERT INTO inventory_pools (id, data)
            SELECT 'persisted_pool', data || '{"id":"persisted_pool","tier_1_items":false}'::jsonb
            FROM inventory_pools WHERE id = 'general_supplies';
            UPDATE locations SET data = data || '{"description":"before reseed"}'
            WHERE id = 'accord_market_square';
            """,
        )
    )
    with pytest.raises(ValueError, match="TypeScript runtime catalog validation failed"):
        asyncio.run(seed_content.main())
    assert "inventory_pools.json: persisted_pool: /tier_1_items:" in capfd.readouterr().err
    assert asyncio.run(rows(fresh_migrated_db)) == before


def test_valid_seed_commits_creatures_and_map(fresh_migrated_db, monkeypatch, capsys):
    monkeypatch.setenv("DATABASE_URL", fresh_migrated_db)
    asyncio.run(seed_content.main())
    assert "default (fixtures enabled)" in capsys.readouterr().out
    snapshot = asyncio.run(rows(fresh_migrated_db))
    fixtures = json.loads((pack_file("players.json")).read_text())
    assert {r["player_id"] for r in snapshot["players"]} == {p["player_id"] for p in fixtures}
    assert {(r["player_id"], r["location_id"]) for r in snapshot["player_map_progress"]} == {
        (p["player_id"], p["location_id"]) for p in fixtures
    }
    counts = asyncio.run(row_counts(fresh_migrated_db))
    assert counts["creatures"] == len(json.loads((pack_file("creatures.json")).read_text()))

    async def seeded_creature_ids():
        conn = await asyncpg.connect(fresh_migrated_db)
        try:
            return {row["id"] for row in await conn.fetch("SELECT id FROM creatures")}
        finally:
            await conn.close()

    assert asyncio.run(seeded_creature_ids()) >= {
        "hollow_shadeling",
        "hollow_hollowmoth",
        "grey_wolf",
        "wild_boar",
        "giant_spider",
        "bandit",
        "thornveld_stalker",
        "corrupted_treant",
    }
    assert counts["player_map_progress"] > 0

    async def seeded_locations():
        conn = await asyncpg.connect(fresh_migrated_db)
        try:
            return {
                row["id"]: json.loads(row["data"])["terrain"]
                for row in await conn.fetch("SELECT id, data FROM locations")
            }
        finally:
            await conn.close()

    expected = {row["id"]: row["terrain"] for row in json.loads((pack_file("locations.json")).read_text())}
    assert asyncio.run(seeded_locations()) == expected
    before = asyncio.run(rows(fresh_migrated_db))
    asyncio.run(seed_content.main())
    assert asyncio.run(rows(fresh_migrated_db)) == before
    asyncio.run(
        rows(
            fresh_migrated_db,
            """
        UPDATE gathering_nodes SET data = data || '{"quantity":0,"discovered":true}';
    """,
        )
    )
    asyncio.run(seed_content.main())
    assert [r["data"] for r in asyncio.run(rows(fresh_migrated_db))["gathering_nodes"]] == [
        r["data"] for r in before["gathering_nodes"]
    ]


@pytest.fixture(autouse=True)
def default_mode(monkeypatch):
    monkeypatch.delenv("SEED_PRODUCTION", raising=False)
    monkeypatch.setenv("CONTENT_CACHE_PREFIX", "seed-atomic-" + uuid.uuid4().hex + ":")


async def rows(dsn, sql=None):
    conn = await asyncpg.connect(dsn)
    try:
        if sql:
            await conn.execute(sql)
        return {
            table: [
                json.loads(r["row"])
                for r in await conn.fetch(
                    f"SELECT row_to_json(t)::text AS row FROM {table} t ORDER BY row_to_json(t)::text"
                )
            ]
            for table in set(seed_content.TABLE_MAP.values()) | {"player_map_progress"}
        }
    finally:
        await conn.close()


def test_reseed_replaces_a_renamed_action_sound(fresh_migrated_db, tmp_path, monkeypatch):
    pack = scratch_pack(tmp_path, monkeypatch)
    monkeypatch.setenv("DATABASE_URL", fresh_migrated_db)
    asyncio.run(seed_content.main())

    path = pack / "action_sounds.json"
    sounds = json.loads(path.read_text())
    original = next(row for row in sounds if row["export"] == "ACTION_TRAVEL")
    old_id = original["id"]
    original["id"] = "action_travel_road"
    path.write_text(json.dumps(sounds))

    asyncio.run(seed_content.main())

    saved = asyncio.run(rows(fresh_migrated_db))["action_sounds"]
    assert {row["id"] for row in saved} == {row["id"] for row in sounds}
    assert all(row["id"] != old_id for row in saved)


def test_production_reseed_preserves_rows_and_deploys_authored_edits(fresh_migrated_db, monkeypatch, capsys):
    monkeypatch.setenv("DATABASE_URL", fresh_migrated_db)
    monkeypatch.setenv("SEED_PRODUCTION", "1")
    asyncio.run(seed_content.main())
    assert "production" in capsys.readouterr().out
    initial = asyncio.run(rows(fresh_migrated_db))
    assert initial["creatures"] and initial["locations"] and initial["gathering_nodes"]
    assert initial["players"] == initial["player_map_progress"] == []
    before = asyncio.run(
        rows(
            fresh_migrated_db,
            """
        INSERT INTO players (player_id, data) VALUES ('live_player', '{"name":"Live","level":3}');
        INSERT INTO player_map_progress (player_id, location_id, data)
        VALUES ('live_player', 'accord_guild_hall', '{"connections":["live"]}');
        UPDATE gathering_nodes SET data = data || '{"quantity":0,"discovered":true}';
    """,
        )
    )
    asyncio.run(seed_content.main())
    assert asyncio.run(rows(fresh_migrated_db)) == before
    location = before["locations"][0]
    node = before["gathering_nodes"][0]
    asyncio.run(
        rows(
            fresh_migrated_db,
            f"""
        UPDATE locations SET data = data || '{{"description":"stale"}}' WHERE id = '{location["id"]}';
        UPDATE gathering_nodes SET data = data || '{{"respawn_days":999}}' WHERE id = '{node["id"]}';
    """,
        )
    )
    asyncio.run(seed_content.main())
    after = asyncio.run(rows(fresh_migrated_db))
    # Authored changes deploy while the node's depleted quantity and discovery survive.
    for actual, original in zip(after["locations"], before["locations"], strict=True):
        if actual["id"] == location["id"]:
            assert actual["data"] == original["data"]
        else:
            assert actual == original
    for table in before.keys() - {"locations", "gathering_nodes"}:
        assert after[table] == before[table]
    for actual, original in zip(after["gathering_nodes"], before["gathering_nodes"], strict=True):
        assert actual["data"] == original["data"]
        if actual["id"] != node["id"]:
            assert actual == original


@pytest.mark.parametrize("contamination", ["players", "progress"])
def test_production_refuses_named_fixtures_atomically(fresh_migrated_db, tmp_path, monkeypatch, capsys, contamination):
    pack = scratch_pack(tmp_path, monkeypatch)
    monkeypatch.setenv("DATABASE_URL", fresh_migrated_db)
    fixtures = json.loads((pack / "players.json").read_text())
    fixtures.append(dict(fixtures[0], player_id="second_fixture"))
    (pack / "players.json").write_text(json.dumps(fixtures))
    asyncio.run(seed_content.main())
    if contamination == "progress":
        asyncio.run(
            rows(
                fresh_migrated_db,
                """
            ALTER TABLE player_map_progress DROP CONSTRAINT fk_player_map_progress_player;
            DELETE FROM players;
        """,
            )
        )
    before = asyncio.run(rows(fresh_migrated_db))
    capsys.readouterr()
    monkeypatch.setenv("SEED_PRODUCTION", "1")
    with pytest.raises(SystemExit) as refusal:
        asyncio.run(seed_content.main())
    assert refusal.value.code != 0
    output = capsys.readouterr().out
    assert "fixture" in output
    assert all(p["player_id"] in output for p in fixtures)
    assert asyncio.run(rows(fresh_migrated_db)) == before


@pytest.mark.parametrize("fixtures", [None, [], [{"player_id": ""}]])
def test_production_requires_fixture_inventory(fresh_migrated_db, tmp_path, monkeypatch, capsys, fixtures):
    pack = scratch_pack(tmp_path, monkeypatch, copy=False)
    monkeypatch.setenv("DATABASE_URL", fresh_migrated_db)
    monkeypatch.setenv("SEED_PRODUCTION", "1")
    if fixtures is not None:
        (pack / "players.json").write_text(json.dumps(fixtures))
    with pytest.raises(SystemExit):
        asyncio.run(seed_content.main())
    expected = (
        "players.json: missing bound pack file"
        if fixtures is None
        else "players.json: <file>: /: expected nonempty world corpus"
        if not fixtures
        else "players.json: <row 0>: /player_id:"
    )
    assert expected in capsys.readouterr().out
    assert all(count == 0 for count in asyncio.run(row_counts(fresh_migrated_db)).values())


@pytest.mark.parametrize("mode", ["", "1"])
def test_invalid_weapon_catalog_rolls_back(fresh_migrated_db, tmp_path, monkeypatch, capfd, mode):
    pack = scratch_pack(tmp_path, monkeypatch)
    from test_weapon_proficiency import FIXTURE, mutate

    monkeypatch.setenv("DATABASE_URL", fresh_migrated_db)
    monkeypatch.setenv("SEED_PRODUCTION", mode)
    asyncio.run(seed_content.main())
    before = asyncio.run(rows(fresh_migrated_db))
    path = pack / "items.json"
    original = path.read_text()
    catalog = json.loads(original)
    invalid_bonus = {"set": {"damage_bonus": 0}, "delete": []}
    invalid_range = FIXTURE["malformed_weapons"]["weapon_range_unknown"]

    path.write_text(
        json.dumps([mutate(row, invalid_bonus) if row["id"] == "quality_longsword" else row for row in catalog])
    )
    with pytest.raises(SystemExit) as refusal:
        asyncio.run(seed_content.main())
    assert refusal.value.code == 1
    assert "items.json: quality_longsword: /damage_bonus:" in capfd.readouterr().out
    assert asyncio.run(rows(fresh_migrated_db)) == before

    path.write_text(
        json.dumps([mutate(row, invalid_range) if row["id"] == "dagger_balanced" else row for row in catalog])
    )
    with pytest.raises(SystemExit) as refusal:
        asyncio.run(seed_content.main())
    assert refusal.value.code == 1
    assert re.search(r"items\.json: dagger_balanced: .*weapon_range", capfd.readouterr().out)
    assert asyncio.run(rows(fresh_migrated_db)) == before


def test_seed_refuses_unknown_archetype_weapon_token(fresh_migrated_db, tmp_path, monkeypatch, capsys):
    pack = scratch_pack(tmp_path, monkeypatch)
    monkeypatch.setenv("DATABASE_URL", fresh_migrated_db)
    path = pack / "archetypes.json"
    catalog = json.loads(path.read_text())
    warrior = next(row for row in catalog if row["id"] == "warrior")
    warrior["weapon_proficiencies"].append("unknown_weapon")
    path.write_text(json.dumps(catalog))

    with pytest.raises(SystemExit):
        asyncio.run(seed_content.main())

    assert "archetypes.json: warrior: /weapon_proficiencies:" in capsys.readouterr().out
    assert not any(asyncio.run(row_counts(fresh_migrated_db)).values())


def test_seed_rejects_unknown_wild_shape_creature(fresh_migrated_db, tmp_path, monkeypatch, capfd):
    pack = scratch_pack(tmp_path, monkeypatch)
    monkeypatch.setenv("DATABASE_URL", fresh_migrated_db)
    path = pack / "spells.json"
    catalog = json.loads(path.read_text())
    spell = next(row for row in catalog if row["id"] == "primal_wild_shape")
    spell["wild_shape"]["forms"][0]["creature_id"] = "missing_beast"
    path.write_text(json.dumps(catalog))

    with pytest.raises(SystemExit) as refusal:
        asyncio.run(seed_content.main())
    assert refusal.value.code == 1
    output = capfd.readouterr().out
    assert "Validation FAILED: spells.json" in output
    assert any("primal_wild_shape" in line and "missing_beast" in line for line in output.splitlines())


def test_seed_refreshes_implementation_registry(fresh_migrated_db, tmp_path, monkeypatch, capfd):
    pack = scratch_pack(tmp_path, monkeypatch)
    monkeypatch.setenv("DATABASE_URL", fresh_migrated_db)
    path = pack / "engine_implementations.json"
    authored = json.loads(path.read_text())

    async def persisted():
        conn = await asyncpg.connect(fresh_migrated_db)
        try:
            return json.loads(
                await conn.fetchval("SELECT data FROM engine_implementations WHERE id = 'engine_implementations'")
            )
        finally:
            await conn.close()

    asyncio.run(seed_content.main())
    assert asyncio.run(persisted()) == authored
    revised = dict(authored, kaelen_warriors_endurance="revised.handler")
    path.write_text(json.dumps(revised))
    asyncio.run(seed_content.main())
    assert asyncio.run(persisted()) == revised

    del revised["kaelen_warriors_endurance"]
    path.write_text(json.dumps(revised))
    with pytest.raises(SystemExit) as refusal:
        asyncio.run(seed_content.main())
    assert refusal.value.code == 1
    output = capfd.readouterr().out
    assert "Validation FAILED: gods.json" in output
    assert "kaelen.layer_3_tier_abilities.acknowledged.implementation_id" in output
    assert asyncio.run(persisted()) == dict(revised, kaelen_warriors_endurance="revised.handler")
