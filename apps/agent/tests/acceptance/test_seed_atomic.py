import asyncio
import importlib
import json
import re

import asyncpg
import pytest
from acceptance._seed_snapshot import default_mode as default_mode
from acceptance._seed_snapshot import row_counts, rows
from acceptance.still_action_exemplar import shipped_rejection
from acceptance.test_creature_catalog import seed_content
from pack_files import pack_file, scratch_pack

from patron_passives import effective_hp
from world_schema import row_errors


@pytest.mark.parametrize(
    "kind",
    [
        "creature",
        "creature_condition",
        "seed_unregistered_rejection",
        "check_unregistered_rejection",
        "npc_default_disposition",
        "unbound_pack_file",
        "prompt_world",
        "idle_chatter",
        "errand_frames",
        "missing_allowed_errand_frame",
        "gathering_node",
        "location_terrain",
        "production",
        "ambience",
        "recipe_material",
        "material_rarity",
        "training_mentor",
        "training_first_half",
        "training_second_half",
        "voice_provider_collision",
        "missing_family_rules",
        "malformed_family_rules",
        "missing_executed_action",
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
    elif kind in ("seed_unregistered_rejection", "check_unregistered_rejection"):
        path = pack / "creatures.json"
        creatures = json.loads(path.read_text())
        creature = next(row for row in creatures if row["id"] == "hollow_shadeling")
        creature["actives"] = [shipped_rejection()]
        assert row_errors("creatures", creature) == []
        path.write_text(json.dumps(creatures))
        expected = "has unknown kind 'rejection'"
        if kind == "check_unregistered_rejection":
            assert importlib.import_module("content_check").main() == 1
            assert expected in capsys.readouterr().out
            return
    elif kind == "creature_condition":
        path = pack / "creatures.json"
        rows = json.loads(path.read_text())
        creature = next(row for row in rows if row["id"] == "hollow_veilrender")
        creature["attacks"][1]["applies_condition"] = "unimplemented_condition"
        path.write_text(json.dumps(rows))
        expected = (
            "creatures.json: hollow_veilrender: /attacks/1/applies_condition: 'unimplemented_condition' is not one of"
        )
    elif kind == "npc_default_disposition":
        path = pack / "npcs.json"
        rows = json.loads(path.read_text())
        npc = next(row for row in rows if row["id"] == "fixture_guide")
        npc["default_disposition"] = "unknown_disposition"
        path.write_text(json.dumps(rows))
        expected = "npcs.json: fixture_guide: /default_disposition: 'unknown_disposition' is not one of"
    elif kind == "missing_executed_action":
        path = pack / "creatures.json"
        rows = json.loads(path.read_text())
        owner = next(row for row in rows if row.get("encounter_family") == "choir")
        owner["passives"] = [action for action in owner["passives"] if action["name"] != "No Physical Form"]
        path.write_text(json.dumps(rows))
        expected = f"encounter family 'choir' owner {owner['id']!r}: executed action 'No Physical Form' is not authored"
    elif kind in ("missing_family_rules", "malformed_family_rules"):
        module = json.loads((pack / "encounter_families.json").read_text())["choir"]
        provider = importlib.import_module(module)
        expected = f"encounter family 'choir' module {module!r}: CREATURE_RULES:"
        if kind == "missing_family_rules":
            monkeypatch.delattr(provider, "CREATURE_RULES", raising=False)
            expected += " required export is missing"
        else:
            monkeypatch.setattr(provider, "CREATURE_RULES", {}, raising=False)
            expected += " expected CreatureRules"
    elif kind == "voice_provider_collision":
        seed = seed_content.seed

        async def corrupt_seeded_voice(connection: asyncpg.Connection, **kwargs) -> dict[str, int]:
            counts = await seed(connection, **kwargs)
            await connection.execute(
                """UPDATE voice_registry
                   SET data = jsonb_set(data, '{inworld_voice}', (
                       SELECT data->'inworld_voice' FROM voice_registry WHERE character_id = 'DM_NARRATOR'
                   ))
                   WHERE character_id = 'FIXTURE_GUIDE'"""
            )
            return counts

        monkeypatch.setattr(seed_content, "seed", corrupt_seeded_voice)
        expected = "voice_registry.json: FIXTURE_GUIDE: /inworld_voice:"
    elif kind == "prompt_world":
        path = pack / "prompt_world.json"
        row = json.loads(path.read_text())
        del row["title"]
        path.write_text(json.dumps(row))
        expected = "prompt_world.json: prompt_world: /title: required property is missing"
    elif kind in ("idle_chatter", "errand_frames", "missing_allowed_errand_frame"):
        path = pack / "companions.json"
        rows = json.loads(path.read_text())
        rook = next(row for row in rows if row["id"] == "fixture_rook")
        if kind == "missing_allowed_errand_frame":
            del rook["errand_frames"]["social"]
            expected = "companions.json: fixture_rook: /errand_frames/social: missing frame for allowed errand"
        else:
            del rook[kind]
            expected = f"companions.json: fixture_rook: /{kind}: required property is missing"
        path.write_text(json.dumps(rows))
        assert importlib.import_module("content_check").main() == 1
        assert expected in capsys.readouterr().out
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
    elif kind == "material_rarity":
        path = pack / "materials_catalog.json"
        rows = json.loads(path.read_text())
        rows[0]["rarity"] = "mythic"
        path.write_text(json.dumps(rows))
        expected = f"materials_catalog.json: {rows[0]['id']}: /rarity: 'mythic' is not one of"
    elif kind == "training_mentor":
        path = pack / "training_programs.json"
        rows = json.loads(path.read_text())
        rows[0]["mentor_id"] = "missing_mentor"
        path.write_text(json.dumps(rows))
        expected = f"training_programs.json: {rows[0]['id']}: /mentor_id: unknown npcs reference"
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
            "fixture_quay",
            '{"exits":{"east":{"destination":"missing_persisted_location"}}}',
            "",
            "exits.east.destination: unknown destination 'missing_persisted_location'",
        ),
        (
            "npcs",
            "fixture_guide",
            '{"default_disposition":"unknown_disposition"}',
            "effect_shorthand",
            "/default_disposition: 'unknown_disposition' is not one of",
        ),
        (
            "scenes",
            "fixture_bell_scene",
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
            WHERE id = 'fixture_quay';
            """,
        )
    )
    assert any(row["id"] == "persisted_orphan" for row in before[table])
    with pytest.raises(SystemExit) as refusal:
        asyncio.run(seed_content.main())
    assert refusal.value.code == 1
    assert f"{table}.json: persisted_orphan: {diagnostic}" in capsys.readouterr().out
    assert asyncio.run(rows(fresh_migrated_db)) == before


@pytest.mark.parametrize(
    "table, source, patch, diagnostic",
    [
        (
            "errand_templates",
            "fixture_fetch_cord",
            '{"duration_min_seconds":false}',
            "/duration_min_seconds: must be number",
        ),
        ("inventory_pools", "fixture_supply_stock", '{"tier_1_items":false}', "/tier_1_items:"),
        (
            "archetype_abilities",
            "warrior_iron_stance",
            '{"applies_condition":"unimplemented_condition"}',
            "/applies_condition: must be equal to one of the allowed values",
        ),
    ],
)
def test_reseed_rolls_back_when_typescript_refuses_persisted_row(
    fresh_migrated_db, monkeypatch, capfd, table, source, patch, diagnostic
):
    monkeypatch.setenv("DATABASE_URL", fresh_migrated_db)
    asyncio.run(seed_content.main())
    before = asyncio.run(
        rows(
            fresh_migrated_db,
            f"""
            INSERT INTO {table} (id, data)
            SELECT 'persisted_orphan', data || '{patch}'::jsonb || '{{"id":"persisted_orphan"}}'
            FROM {table} WHERE id = '{source}';
            UPDATE locations SET data = data || '{{"description":"before reseed"}}'
            WHERE id = 'fixture_quay';
            """,
        )
    )
    assert any(row["id"] == "persisted_orphan" for row in before[table])
    with pytest.raises(ValueError, match="TypeScript runtime catalog validation failed"):
        asyncio.run(seed_content.main())
    assert f"{table}.json: persisted_orphan: {diagnostic}" in capfd.readouterr().err
    assert asyncio.run(rows(fresh_migrated_db)) == before


def test_seed_refuses_empty_required_runtime_table(fresh_migrated_db, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", fresh_migrated_db)
    seed = seed_content.seed

    async def empty_prompt_world(connection: asyncpg.Connection, **kwargs) -> dict[str, int]:
        counts = await seed(connection, **kwargs)
        await connection.execute("DELETE FROM prompt_world")
        return counts

    monkeypatch.setattr(seed_content, "seed", empty_prompt_world)
    with pytest.raises(ValueError, match=r"^prompt_world produced no rows$"):
        asyncio.run(seed_content.main())
    assert not any(asyncio.run(row_counts(fresh_migrated_db)).values())


def test_valid_seed_commits_creatures_and_map(fresh_migrated_db, monkeypatch, capsys):
    monkeypatch.setenv("DATABASE_URL", fresh_migrated_db)
    asyncio.run(seed_content.main())
    assert "default (fixtures enabled)" in capsys.readouterr().out
    snapshot = asyncio.run(rows(fresh_migrated_db))
    fixtures = json.loads((pack_file("players.json")).read_text())
    assert {r["player_id"] for r in snapshot["players"]} == {p["player_id"] for p in fixtures}
    companions = json.loads(pack_file("companions.json").read_text())
    for row in snapshot["players"]:
        player = row["data"]
        assert player["hp"]["effective_max"] == effective_hp(player)["max"]
        assert [entry["id"] for entry in companions if player["class"] in entry["complements"]] == [
            player["companion"]["assigned_id"]
        ]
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
