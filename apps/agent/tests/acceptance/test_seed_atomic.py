import asyncio
import importlib
import json
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit

import asyncpg
import pytest
from acceptance._seed_snapshot import default_mode as default_mode
from acceptance._seed_snapshot import row_counts, rows
from acceptance.market_seed_cases import assert_market_errors, author_market_errors
from acceptance.still_action_exemplar import shipped_rejection
from acceptance.test_creature_catalog import seed_content
from pack_files import pack_file, scratch_pack

from patron_passives import effective_hp
from world_schema import row_errors

ROOT = Path(__file__).resolve().parents[4]


@pytest.mark.parametrize(
    "kind",
    [
        "duplicate_quest_stage",
        "unknown_quest_npc",
        "wrong_prerequisite_stage",
        "creature",
        "world_clock",
        "zero_season",
        "creature_condition",
        "seed_unregistered_rejection",
        "check_unregistered_rejection",
        "npc_default_disposition",
        "npc_schedule",
        "unbound_pack_file",
        "prompt_world",
        "idle_chatter",
        "errand_frames",
        "missing_allowed_errand_frame",
        "gathering_node",
        "market_events",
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
    if kind == "market_events":
        market_errors = author_market_errors(pack)
        check_status = importlib.import_module("content_check").main()
        check_output = capsys.readouterr().out
        expected = "events.json:"
    elif kind == "duplicate_quest_stage":
        path = pack / "quests.json"
        quests = json.loads(path.read_text())
        quest = quests[0]
        stage = quest["stages"][0]
        quest["stages"].append(stage)
        path.write_text(json.dumps(quests))
        expected = f"quests.json: {quest['id']}: stages: duplicate stage id {stage['id']!r}"
        assert importlib.import_module("content_check").main() == 1
        assert expected in capsys.readouterr().out
    elif kind == "wrong_prerequisite_stage":
        path = pack / "quests.json"
        quests = json.loads(path.read_text())
        quest = next(row for row in quests if row["id"] == "fixture_beacon_watch")
        quest["prerequisite"] = {"all": [{"quest_stage": {"quest": "fixture_bell", "stage": "fixture_take_watch"}}]}
        path.write_text(json.dumps(quests))
        expected = (
            "quests.json: fixture_beacon_watch: /prerequisite/all/0/quest_stage/stage: "
            "unknown stage 'fixture_take_watch' in quest 'fixture_bell'"
        )
    elif kind == "unknown_quest_npc":
        path = pack / "quests.json"
        quests = json.loads(path.read_text())
        quest = next(row for row in quests if row["id"] == "fixture_bell")
        quest["stages"][0]["completion_conditions"] = {
            "type": "npc_interaction",
            "npc": "fixture_gude_typo",
            "topic": "the tide bell",
        }
        path.write_text(json.dumps(quests))
        expected = "quests.json: fixture_bell: stages[0].completion_conditions.npc: unknown NPC 'fixture_gude_typo'"
    elif kind == "creature":
        path = pack / "creatures.json"
        rows = json.loads(path.read_text())
        rows[0]["level"] = "8"
        path.write_text(json.dumps(rows))
        expected = "hollow_shade: /level:"
    elif kind in ("seed_unregistered_rejection", "check_unregistered_rejection"):
        path = pack / "creatures.json"
        creatures = json.loads(path.read_text())
        creature = next(row for row in creatures if row["id"] == "hollow_shade")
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
        creature = next(row for row in rows if row["id"] == "hollow_riftbreaker")
        creature["attacks"][1]["applies_condition"] = "unimplemented_condition"
        path.write_text(json.dumps(rows))
        expected = (
            "creatures.json: hollow_riftbreaker: /attacks/1/applies_condition: 'unimplemented_condition' is not one of"
        )
    elif kind == "npc_schedule":
        path = pack / "npcs.json"
        rows = json.loads(path.read_text())
        npc = next(row for row in rows if row["id"] == "fixture_guide")
        npc["schedule"] = {"07:60-22:00": "fixture_quay"}
        path.write_text(json.dumps(rows))
        expected = "npcs.json: fixture_guide: /schedule: '07:60-22:00': invalid start minute"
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
    elif kind == "zero_season":
        path = pack / "world_clock.json"
        clock = json.loads(path.read_text())
        clock["season_length_days"] = 0
        path.write_text(json.dumps(clock))
        expected = "world_clock.json: world_clock: /season_length_days:"
        assert importlib.import_module("content_check").main() == 1
        assert expected in capsys.readouterr().out
    elif kind == "world_clock":
        path = pack / "world_clock.json"
        clock = json.loads(path.read_text())
        clock["periods"]["dusk"] = clock["periods"]["afternoon"]
        path.write_text(json.dumps(clock))
        expected = "world_clock.json: world_clock: /periods/dusk: must start after"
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
    if kind == "market_events":
        assert check_status == 1
        assert_market_errors(check_output, market_errors)
        assert_market_errors(output, market_errors)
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


def test_valid_seed_commits_creatures_and_map(fresh_migrated_db, monkeypatch, capsys):
    monkeypatch.setenv("DATABASE_URL", fresh_migrated_db)
    asyncio.run(seed_content.main())
    output = capsys.readouterr().out
    assert "default (fixtures enabled)" in output
    target = urlsplit(fresh_migrated_db)
    done = next(line for line in output.splitlines() if line.startswith("Done:"))
    assert f"host={target.hostname} port={target.port} database={target.path.lstrip('/')}" in done
    snapshot = asyncio.run(rows(fresh_migrated_db))
    for catalog in ("audio_manifest", "location_art"):
        authored = json.loads(pack_file(f"{catalog}.json").read_text())
        assert {row["id"]: row["data"] for row in snapshot[catalog]} == {row["id"]: row for row in authored}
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
        "hollow_shade",
        "hollow_dustwing",
        "grey_wolf",
        "wild_boar",
        "giant_spider",
        "bandit",
        "thornwall_stalker",
        "corrupted_barkwalker",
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
    changed = asyncio.run(
        rows(
            fresh_migrated_db,
            """
        UPDATE gathering_nodes SET data = data || '{"quantity":0,"discovered":true}';
        UPDATE npc_state
        SET data = jsonb_set(data || '{"location":"fixture_path"}', '{hp,current}', '3');
        """,
        )
    )
    assert [r["data"] for r in changed["npc_state"]] != [r["data"] for r in before["npc_state"]]
    asyncio.run(seed_content.main())
    reset = asyncio.run(rows(fresh_migrated_db))
    for table in ("gathering_nodes", "npc_state"):
        assert [r["data"] for r in reset[table]] == [r["data"] for r in before[table]], table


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


@pytest.mark.parametrize("table_exists", [True, False], ids=["table-present", "table-absent"])
def test_schema_registration_seeds_catalog(fresh_migrated_db, tmp_path, monkeypatch, table_exists):
    pack = scratch_pack(tmp_path, monkeypatch)
    monkeypatch.setenv("DATABASE_URL", fresh_migrated_db)
    name = "seed_policy_probe"
    item = dict(json.loads((pack / "items.json").read_text())[0], id=name)
    (pack / f"{name}.json").write_text(json.dumps([item]))

    async def query(sql):
        conn = await asyncpg.connect(fresh_migrated_db)
        try:
            return await conn.fetchval(sql)
        finally:
            await conn.close()

    if table_exists:
        asyncio.run(query("CREATE TABLE seed_policy_probe (id text PRIMARY KEY, data jsonb NOT NULL)"))
    before = asyncio.run(rows(fresh_migrated_db))
    child = """
import asyncio
import sys
sys.path[:0] = ["scripts", "apps/agent"]
import asyncpg
from content_world_rows import WORLD_SCHEMAS

WORLD_SCHEMAS["seed_policy_probe.json"] = ("items.schema.json", "id")
import seed_content

try:
    asyncio.run(seed_content.main())
except asyncpg.UndefinedTableError as error:
    sys.exit(f"{error.sqlstate}: {error}")
"""
    result = subprocess.run([sys.executable, "-c", child], cwd=ROOT, capture_output=True, text=True)
    if table_exists:
        assert result.returncode == 0, result.stdout + result.stderr
        saved = asyncio.run(query("SELECT data FROM seed_policy_probe WHERE id = 'seed_policy_probe'"))
        assert saved is not None and json.loads(saved) == item
    else:
        assert result.returncode != 0
        assert f'42P01: relation "public.{name}" does not exist' in result.stderr, result.stdout + result.stderr
        assert asyncio.run(rows(fresh_migrated_db)) == before
