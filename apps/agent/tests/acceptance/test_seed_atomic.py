import asyncio
import importlib
import json
import shutil
import uuid

import asyncpg
import pytest
from acceptance.test_creature_catalog import ROOT, seed_content


async def row_counts(dsn):
    conn = await asyncpg.connect(dsn)
    try:
        tables = set(seed_content.TABLE_MAP.values()) | {"player_map_progress"}
        return {table: await conn.fetchval(f"SELECT count(*) FROM {table}") for table in tables}
    finally:
        await conn.close()


@pytest.mark.parametrize("kind", ["creature", "gathering_node", "location_terrain", "production", "ambience"])
def test_invalid_content_rolls_back_every_table(fresh_migrated_db, tmp_path, monkeypatch, capsys, kind):
    monkeypatch.setenv("DATABASE_URL", fresh_migrated_db)
    if kind == "production":
        monkeypatch.setenv("SEED_PRODUCTION", "1")
    monkeypatch.setattr(seed_content, "CONTENT_DIR", tmp_path)
    shutil.copytree(ROOT / "content", tmp_path, dirs_exist_ok=True)
    if kind == "creature":
        path = tmp_path / "creatures.json"
        rows = json.loads(path.read_text())
        rows[0]["level"] = 8.0
        path.write_text(json.dumps(rows))
        expected = "hollow_shadeling: level: expected integer"
    elif kind == "ambience":
        path = tmp_path / "locations.json"
        rows = json.loads(path.read_text())
        rows[0]["ambient_sounds"] = "missing_seed_ambience"
        path.write_text(json.dumps(rows))
        expected = f"{rows[0]['id']}: ambient_sounds: unknown soundscape"
    elif kind == "location_terrain":
        path = tmp_path / "locations.json"
        rows = json.loads(path.read_text())
        invalid_rows = [row for row in rows if row["region_type"] == "city"][:5]
        invalid_rows[0].pop("terrain", None)
        for row, value in zip(invalid_rows[1:], ["unknown_terrain", "mountain", None, 42], strict=True):
            row["terrain"] = value
        path.write_text(json.dumps(rows))
        expected = invalid_rows[0]["id"]
    else:
        path = tmp_path / "gathering_nodes.json"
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


def test_valid_seed_commits_creatures_and_map(fresh_migrated_db, monkeypatch, capsys):
    monkeypatch.setenv("DATABASE_URL", fresh_migrated_db)
    asyncio.run(seed_content.main())
    assert "default (fixtures enabled)" in capsys.readouterr().out
    snapshot = asyncio.run(rows(fresh_migrated_db))
    fixtures = json.loads((ROOT / "content/players.json").read_text())
    assert {r["player_id"] for r in snapshot["players"]} == {p["player_id"] for p in fixtures}
    assert {(r["player_id"], r["location_id"]) for r in snapshot["player_map_progress"]} == {
        (p["player_id"], p["location_id"]) for p in fixtures
    }
    counts = asyncio.run(row_counts(fresh_migrated_db))
    assert counts["creatures"] == len(json.loads((ROOT / "content/creatures.json").read_text()))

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

    expected = {row["id"]: row["terrain"] for row in json.loads((ROOT / "content/locations.json").read_text())}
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
    monkeypatch.setenv("DATABASE_URL", fresh_migrated_db)
    shutil.copytree(ROOT / "content", tmp_path, dirs_exist_ok=True)
    fixtures = json.loads((tmp_path / "players.json").read_text())
    fixtures.append(dict(fixtures[0], player_id="second_fixture"))
    (tmp_path / "players.json").write_text(json.dumps(fixtures))
    monkeypatch.setattr(seed_content, "CONTENT_DIR", tmp_path)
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
    monkeypatch.setenv("DATABASE_URL", fresh_migrated_db)
    monkeypatch.setenv("SEED_PRODUCTION", "1")
    monkeypatch.setattr(seed_content, "CONTENT_DIR", tmp_path)
    if fixtures is not None:
        (tmp_path / "players.json").write_text(json.dumps(fixtures))
    with pytest.raises(SystemExit):
        asyncio.run(seed_content.main())
    assert "players.json: expected nonempty fixture corpus with valid player ids" in capsys.readouterr().out
    assert all(count == 0 for count in asyncio.run(row_counts(fresh_migrated_db)).values())


@pytest.mark.parametrize("mode,gate", [("", "both"), ("1", "both"), ("", "python"), ("", "typescript")])
def test_invalid_weapon_catalog_rolls_back(fresh_migrated_db, tmp_path, monkeypatch, capfd, mode, gate):
    from test_weapon_proficiency import FIXTURE, mutate

    seed_catalogs = importlib.import_module("seed_catalogs")
    monkeypatch.setenv("DATABASE_URL", fresh_migrated_db)
    monkeypatch.setenv("SEED_PRODUCTION", mode)
    monkeypatch.setattr(seed_content, "CONTENT_DIR", tmp_path)
    shutil.copytree(ROOT / "content", tmp_path, dirs_exist_ok=True)

    typescript_calls = []
    if gate == "python":

        async def accept_typescript(snapshot):
            typescript_calls.append(snapshot)

        monkeypatch.setattr(seed_catalogs, "_validate_typescript", accept_typescript)
    elif gate == "typescript":
        import archetypes
        import weapon_proficiency

        monkeypatch.setattr(weapon_proficiency, "validate_weapon_profile", lambda *_: None)
        monkeypatch.setattr(archetypes, "parse_weapon_proficiencies", lambda *_: ())

    def check_refusal(file, item_id, mutation, field):
        path = tmp_path / file
        original = path.read_text()
        catalog = json.loads(original)
        path.write_text(json.dumps([mutate(row, mutation) if row["id"] == item_id else row for row in catalog]))
        try:
            with pytest.raises(ValueError) as error:
                asyncio.run(seed_content.main())
            capture = capfd.readouterr()
            diagnostic = f"{error.value}\n{capture.out}\n{capture.err}"
            assert any(item_id in line and field in line for line in diagnostic.splitlines()), diagnostic
            assert ("TypeScript runtime catalog validation failed" in str(error.value)) == (gate != "python")
        finally:
            path.write_text(original)

    invalid_item = (
        "items.json",
        "dagger_balanced",
        FIXTURE["malformed_weapons"]["weapon_range_unknown"],
        "weapon_range",
    )
    invalid_archetype = (
        "archetypes.json",
        "warrior",
        FIXTURE["malformed_proficiencies"]["valid_then_unknown"],
        "weapon_proficiencies",
    )
    invalid_bonus = ("items.json", "quality_longsword", {"set": {"damage_bonus": 0}, "delete": []}, "damage_bonus")
    for args in (invalid_item, invalid_archetype, invalid_bonus):
        check_refusal(*args)
        assert not any(asyncio.run(row_counts(fresh_migrated_db)).values())
    if gate == "python":
        assert len(typescript_calls) == 3
    if gate == "both" and mode == "":
        asyncio.run(seed_content.main())
        before = asyncio.run(rows(fresh_migrated_db))
        assert before["items"] and before["archetypes"]
        for args in (invalid_item, invalid_bonus):
            check_refusal(*args)
            assert asyncio.run(rows(fresh_migrated_db)) == before


@pytest.mark.parametrize("gate", ["python", "typescript"])
def test_seed_rejects_unknown_wild_shape_creature(fresh_migrated_db, tmp_path, monkeypatch, capfd, gate):
    seed_catalogs = importlib.import_module("seed_catalogs")
    monkeypatch.setenv("DATABASE_URL", fresh_migrated_db)
    monkeypatch.setattr(seed_content, "CONTENT_DIR", tmp_path)
    shutil.copytree(ROOT / "content", tmp_path, dirs_exist_ok=True)
    path = tmp_path / "spells.json"
    catalog = json.loads(path.read_text())
    spell = next(row for row in catalog if row["id"] == "primal_wild_shape")
    spell["wild_shape"]["forms"][0]["creature_id"] = "missing_beast"
    path.write_text(json.dumps(catalog))
    if gate == "python":

        async def accept_typescript(_snapshot: dict) -> None:
            return None

        monkeypatch.setattr(seed_catalogs, "_validate_typescript", accept_typescript)

    with pytest.raises(ValueError) as refusal:
        asyncio.run(seed_content.main())
    captured = capfd.readouterr()
    diagnostics = f"{refusal.value}\n{captured.err}"
    assert any("primal_wild_shape" in line and "missing_beast" in line for line in diagnostics.splitlines())
    assert ("TypeScript runtime catalog validation failed" in str(refusal.value)) == (gate == "typescript")


@pytest.mark.parametrize("gate", ["python", "typescript"])
@pytest.mark.parametrize(
    "file,entity,path,bad_value",
    [
        ("inventory_pools.json", "weapons_armor_basic", ("buys",), ["unknown_item_type"]),
        ("inventory_pools.json", "weapons_armor_basic", ("tier_2_items", 0, "item_id"), "missing_item"),
        ("role_archetypes.json", "blacksmith", ("inventory_pool",), "missing_pool"),
        ("npcs.json", "grimjaw_blacksmith", ("inventory_pool",), "missing_pool"),
        ("pricing.json", "economy", ("merchant_gold_sp",), "invalid"),
        ("pricing.json", "economy", ("stock_modifiers", "trade_hub", "tier_3_allowed"), "yes"),
        ("pricing.json", "economy", ("stock_modifiers", "military", "quantity_multiplier"), "missing_pool_key"),
    ],
)
def test_production_reseed_rejects_sale_catalog(
    fresh_migrated_db, tmp_path, monkeypatch, capfd, gate, file, entity, path, bad_value
):
    monkeypatch.setenv("DATABASE_URL", fresh_migrated_db)
    monkeypatch.setenv("SEED_PRODUCTION", "1")
    monkeypatch.setattr(seed_content, "CONTENT_DIR", tmp_path)
    shutil.copytree(ROOT / "content", tmp_path, dirs_exist_ok=True)

    asyncio.run(seed_content.main())
    if path[0] == "tier_2_items":
        asyncio.run(install_legacy_pools(fresh_migrated_db))
    before = asyncio.run(rows(fresh_migrated_db))
    assert before["inventory_pools"] and before["npcs"]
    capfd.readouterr()
    validators = importlib.import_module("seed_catalogs")
    if gate == "python":

        async def accept_typescript(_snapshot: dict) -> None:
            return None

        monkeypatch.setattr(validators, "_validate_typescript", accept_typescript)
    else:
        monkeypatch.setattr(validators, "_validate_python", lambda _snapshot: None)

    content = tmp_path / file
    catalog = json.loads(content.read_text())
    target = next(row for row in catalog if row["id"] == entity)
    *parents, field = path
    for key in parents:
        target = target[key]
    if bad_value == "missing_pool_key":
        del target[field]["black_market"]
    else:
        target[field] = bad_value
    content.write_text(json.dumps(catalog))
    content = tmp_path / "pricing.json"
    pricing = json.loads(content.read_text())
    pricing[0]["repair_cost_sp"]["common"] += 1
    content.write_text(json.dumps(pricing))

    refusal = None
    try:
        asyncio.run(seed_content.main())
    except ValueError as error:
        refusal = error
    assert asyncio.run(rows(fresh_migrated_db)) == before
    assert refusal is not None
    diagnostics = f"{refusal}\n{capfd.readouterr().err}"
    assert any(entity in line and field in line for line in diagnostics.splitlines()), diagnostics
    assert ("TypeScript runtime catalog validation failed" in str(refusal)) == (gate == "typescript")


POOL_FIXTURES = ROOT / "packages/shared/fixtures"


async def install_legacy_pools(dsn: str) -> None:
    legacy = json.loads((POOL_FIXTURES / "legacy-inventory-pools.json").read_text())
    conn = await asyncpg.connect(dsn)
    try:
        async with conn.transaction():
            await conn.execute("DELETE FROM inventory_pools")
            await conn.executemany(
                "INSERT INTO inventory_pools(id, data) VALUES ($1, $2::jsonb)",
                [(row["id"], json.dumps(row)) for row in legacy["pools"]],
            )
            for table, bindings in (("npcs", legacy["npc_bindings"]), ("role_archetypes", legacy["role_bindings"])):
                await conn.executemany(
                    f"UPDATE {table} SET data=jsonb_set(data, '{{inventory_pool}}', $2::jsonb) WHERE id=$1",
                    [(entity, json.dumps(binding)) for entity, binding in bindings.items()],
                )
    finally:
        await conn.close()


def test_production_reseed_upgrades_flat_inventory_pools(fresh_migrated_db, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", fresh_migrated_db)
    monkeypatch.setenv("SEED_PRODUCTION", "1")
    asyncio.run(seed_content.main())
    asyncio.run(install_legacy_pools(fresh_migrated_db))
    asyncio.run(seed_content.main())

    expected = json.loads((POOL_FIXTURES / "inventory-pool-cases.json").read_text())
    after = asyncio.run(rows(fresh_migrated_db))
    variant_ids = set(expected["masterwork_variants"].values())
    assert {row["id"]: row["data"].get("damage_bonus") for row in after["items"] if row["id"] in variant_ids} == {
        item_id: 1 for item_id in variant_ids
    }
    assert {row["id"]: row["data"] for row in after["inventory_pools"]} == {row["id"]: row for row in expected["pools"]}
    assert {row["id"]: row["data"]["inventory_pool"] for row in after["npcs"] if row["data"]["inventory_pool"]} == (
        expected["npc_bindings"]
    )
    assert {row["id"]: row["data"]["inventory_pool"] for row in after["role_archetypes"]} == expected["role_bindings"]
    asyncio.run(seed_content.main())
    assert asyncio.run(rows(fresh_migrated_db)) == after
