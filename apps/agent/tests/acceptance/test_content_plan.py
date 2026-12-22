"""Preview checked releases through the operator CLI against PostgreSQL."""

import json
import subprocess
import sys
from pathlib import Path

import asyncpg
import pytest
from acceptance._seed_snapshot import default_mode as default_mode
from acceptance._seed_snapshot import production_mode, seed_content

# isort: split
import seed_policy  # type: ignore[import-not-found]
from acceptance.content_plan_state import PlanState, catalog_lines, comparable_delta, snapshot
from acceptance.quest_edit_walk import quest_pack_fixture, quest_walk_fixture  # noqa: F401
from pack_files import scratch_pack

from db_mutations_gathering import deplete_node_quantity, mark_node_discovered

ROOT = Path(__file__).resolve().parents[4]
OBSOLETE_IDS = ("market_general", "grimjaw_weapons", "millhaven_supplies")


def plan_command(release_path: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "scripts/content_release.py", "plan", str(release_path)],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )


def release(content: Path, artifact: Path) -> Path:
    from content_release import build, write  # type: ignore[import-not-found]

    write(build(content.parent, artifact.stem), artifact)
    return artifact


@pytest.fixture
def world(fresh_migrated_db: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, str]:
    content = scratch_pack(tmp_path, monkeypatch)
    production_mode(monkeypatch)
    monkeypatch.setenv("DATABASE_URL", fresh_migrated_db)
    return content, fresh_migrated_db


def read_catalog(content: Path, catalog: str) -> list[dict]:
    return json.loads((content / f"{catalog}.json").read_text())


def write_catalog(content: Path, catalog: str, rows: list[dict] | dict) -> None:
    (content / f"{catalog}.json").write_text(json.dumps(rows))


def removable_rows(content: Path) -> dict[str, list[dict]]:
    originals = {
        kind: read_catalog(content, kind)
        for kind in (
            "action_sounds",
            "combat_sounds",
            "cultures",
            "regions",
            "voice_registry",
            "locations",
        )
    }
    extras = {
        "action_sounds": dict(originals["action_sounds"][0], id="action_plan_probe", export="ACTION_PLAN_PROBE"),
        "combat_sounds": dict(originals["combat_sounds"][0], id="combat_plan_probe", export="SOUND_PLAN_PROBE"),
        "cultures": dict(originals["cultures"][0], id="fixture_plan_culture", tie_order=900),
        "regions": dict(originals["regions"][0], id="fixture_plan_region", name="Plan Region"),
        "voice_registry": dict(
            originals["voice_registry"][0],
            character_id="PLAN_PROBE",
            voice_id="PLAN_PROBE",
            inworld_voice="PlanProbe",
            prompt_order=900,
        ),
        "locations": dict(
            originals["locations"][0],
            id="fixture_plan_location",
            exits={},
            name="Plan Location",
            map_position=dict(originals["locations"][0]["map_position"], x=97),
        ),
    }
    for kind, original in originals.items():
        write_catalog(content, kind, [*original, extras[kind]])
    return originals


async def test_plan_matches_production_seed(
    world: tuple[Path, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    content, dsn = world
    originals = removable_rows(content)
    old_release = release(content, tmp_path / "previous.json")
    monkeypatch.setenv("CONTENT_RELEASE", str(old_release))
    await seed_content.main()
    for kind, original in originals.items():
        write_catalog(content, kind, original)
    items = read_catalog(content, "items")
    item = items[0]
    item["weight"] = int(item["weight"])
    item["description"] = "Links clink against a buckle."
    del item["lore"]
    new_item = dict(item, id="fixture_plan_item", name="Plan Item")
    write_catalog(content, "items", [*items, new_item])
    nodes = read_catalog(content, "gathering_nodes")
    node = nodes[0]
    node["respawn_days"] += 1
    new_node = dict(node, id="fixture_plan_node")
    write_catalog(content, "gathering_nodes", [*nodes, new_node])
    manifest = read_catalog(content, "audio_manifest")
    manifest.append({"id": "fixture_preview_score", "kind": "music", "status": "owed"})
    write_catalog(content, "audio_manifest", manifest)
    gods = read_catalog(content, "gods")
    gods[0]["description"] = "An anvil rings twice."
    write_catalog(content, "gods", gods)
    states = read_catalog(content, "npc_state")
    states[0]["description"] = "Neri taps a buckle."
    new_state = dict(states[0], npc_id="fixture_plan_state", name="Plan NPC")
    write_catalog(content, "npc_state", [*states, new_state])
    clock = json.loads((content / "world_clock.json").read_text())
    clock["periods"]["morning"] += 1
    write_catalog(content, "world_clock", clock)
    artifact = release(content, tmp_path / "next.json")
    conn = await asyncpg.connect(dsn)
    try:
        await mark_node_discovered(node["id"], conn=conn)
        await deplete_node_quantity(node["id"], node["quantity"], conn=conn)
        await conn.execute('UPDATE npc_state SET data = data || \'{"location": "fixture_path"}\'')
        on_release = await snapshot(conn)
        result = plan_command(old_release)
        assert result.returncode == 0, result.stderr
        assert "No catalog changes." in result.stdout
        assert await snapshot(conn) == on_release
        await conn.executemany(
            "INSERT INTO inventory_pools (id, data) VALUES ($1, '{}')", [(identity,) for identity in OBSOLETE_IDS]
        )
        before = await snapshot(conn)
        result = plan_command(artifact)
        assert result.returncode == 0, result.stderr
        assert await snapshot(conn) == before
        forecast = catalog_lines(result.stdout)
        assert forecast["world_clock"] == {"world_clock": "changed [periods]"}
        assert forecast["items"] == {item["id"]: "changed [description, lore]", new_item["id"]: "added"}
        assert forecast["gathering_nodes"] == {node["id"]: "changed [respawn_days]", new_node["id"]: "added"}
        assert forecast["gods"] == {gods[0]["god_id"]: "changed [description]"}
        assert "audio_manifest" not in forecast
        assert forecast["npc_state"] == {new_state["npc_id"]: "added"}
        assert forecast["inventory_pools"] == {identity: "retired (delete)" for identity in OBSOLETE_IDS}
        assert forecast.pop("locations") == {"fixture_plan_location": "retired (absent, kept)"}
        for kind in ("action_sounds", "combat_sounds", "cultures", "regions", "voice_registry"):
            assert list(forecast[kind].values()) == ["retired (delete)"]
        assert "merchant shelf pruning and player projection stamping" in result.stdout

        monkeypatch.setenv("CONTENT_RELEASE", str(artifact))
        await seed_content.main()
        after = await snapshot(conn)
        keys = {
            table: seed_policy.PK_COLUMN.get(table, "id")
            for table in seed_policy.TABLE_MAP.values()
            if table != "players"
        }
        assert comparable_delta(before, after, keys) == forecast
        assert before["players"] == after["players"] == []
        result = plan_command(artifact)
        assert result.returncode == 0, result.stderr
        # The retired location stays in the world and remains listed on subsequent plans.
        assert "No catalog changes." in result.stdout
        assert catalog_lines(result.stdout) == {"locations": {"fixture_plan_location": "retired (absent, kept)"}}
        assert await snapshot(conn) == after
    finally:
        await conn.close()


async def test_calendar_refusal_keeps_other_changes(world: tuple[Path, str], tmp_path: Path) -> None:
    content, dsn = world
    await seed_content.main()
    fixture = read_catalog(content, "players")[0]
    conn = await asyncpg.connect(dsn)
    try:
        await conn.execute("ALTER TABLE player_map_progress DROP CONSTRAINT fk_player_map_progress_player")
        await conn.execute(
            "INSERT INTO player_map_progress (player_id, location_id, data) VALUES ($1, $2, '{}')",
            fixture["player_id"],
            fixture["location_id"],
        )
    finally:
        await conn.close()
    path = content / "world_clock.json"
    stored = json.loads(path.read_text())
    requested = dict(stored, epoch="2026-03-04T00:00:00+00:00", day_start_hour=6, day_length_hours=49)
    write_catalog(content, "world_clock", requested)
    items = read_catalog(content, "items")
    items[0]["description"] = "The steel links clink."
    write_catalog(content, "items", items)
    result = plan_command(release(content, tmp_path / "calendar.json"))
    assert result.returncode == 0, result.stderr
    for field in ("epoch", "day_start_hour", "day_length_hours"):
        assert (
            f"world_clock.{field} cannot change in production: stored={stored[field]}, requested={requested[field]}"
            in result.stdout
        )
    assert "Production seed would refuse this release and write nothing:" in result.stdout
    assert "Proposed catalog changes:" in result.stdout
    assert f"production fixture refusal: {fixture['player_id']}" in result.stdout
    assert f"{items[0]['id']}: changed [description]" in result.stdout


async def test_projected_validation_refuses_missing_kept_npc_voice(
    world: tuple[Path, str], tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    content, dsn = world
    originals = removable_rows(content)
    locations = read_catalog(content, "locations")
    locations[-1]["region"] = "fixture_plan_region"
    write_catalog(content, "locations", locations)
    npcs = read_catalog(content, "npcs")
    voices = read_catalog(content, "voice_registry")
    npc = dict(
        npcs[0],
        id="fixture_plan_herald",
        effect_shorthand="fixture_plan_herald",
        voice_id="PLAN_HERALD",
        quest_giver=False,
    )
    voice = dict(
        voices[0], character_id="PLAN_HERALD", voice_id="PLAN_HERALD", inworld_voice="PlanHerald", prompt_order=900
    )
    write_catalog(content, "npcs", [*npcs, npc])
    write_catalog(content, "voice_registry", [*voices, voice])
    await seed_content.main()
    for kind, rows in originals.items():
        write_catalog(content, kind, rows)
    write_catalog(content, "npcs", npcs)
    write_catalog(content, "voice_registry", voices)
    artifact = release(content, tmp_path / "retire-voice.json")
    result = plan_command(artifact)
    assert result.returncode == 0, result.stderr
    assert "Production seed would refuse this release and write nothing:" in result.stdout
    assert "fixture_plan_herald: retired (absent, kept)" in result.stdout
    assert "PLAN_HERALD: retired (delete)" in result.stdout
    region_error = "locations.json: fixture_plan_location: region: unknown region 'fixture_plan_region'"
    assert region_error in result.stdout
    diagnostic = "npcs.json: fixture_plan_herald: /voice_id: unknown voice row 'PLAN_HERALD'"
    assert diagnostic in result.stdout
    monkeypatch.setenv("CONTENT_RELEASE", str(artifact))
    conn = await asyncpg.connect(dsn)
    try:
        before = await snapshot(conn)
        with pytest.raises(SystemExit, match="1"):
            await seed_content.main()
        seed_output = capsys.readouterr().out
        assert diagnostic in seed_output and region_error in seed_output
        assert await snapshot(conn) == before
    finally:
        await conn.close()


async def test_runtime_validation_uses_kept_pools(
    world: tuple[Path, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    content, _ = world
    pools = read_catalog(content, "inventory_pools")
    pricing = read_catalog(content, "pricing")
    pool_id = "fixture_plan_pool"
    multipliers = pricing[0]["stock_modifiers"]["military"]["quantity_multiplier"]
    multipliers[pool_id] = multipliers[pools[0]["id"]]
    write_catalog(content, "inventory_pools", [*pools, dict(pools[0], id=pool_id)])
    write_catalog(content, "pricing", pricing)
    await seed_content.main()

    del multipliers[pool_id]
    write_catalog(content, "inventory_pools", pools)
    write_catalog(content, "pricing", pricing)
    artifact = release(content, tmp_path / "retire-pool.json")
    result = plan_command(artifact)
    assert result.returncode == 0, result.stderr
    assert "Production seed would refuse this release and write nothing:" in result.stdout
    assert f"{pool_id}: retired (absent, kept)" in result.stdout
    assert "economy: changed [stock_modifiers]" in result.stdout
    diagnostic = "pricing[economy].stock_modifiers.military.quantity_multiplier must match the inventory pool ids"
    assert diagnostic in result.stdout
    monkeypatch.setenv("CONTENT_RELEASE", str(artifact))
    with pytest.raises(ValueError) as refused:
        await seed_content.main()
    assert str(refused.value) == diagnostic


async def test_plan_uses_read_only_snapshot_even_when_comparison_fails(
    world: tuple[Path, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import asyncio

    import content_release  # type: ignore[import-not-found]

    content, dsn = world
    await seed_content.main()
    artifact = release(content, tmp_path / "failure.json")
    capsys.readouterr()

    async def compare(conn: asyncpg.Connection, _requested: dict) -> list[str]:
        assert await conn.fetchval("SHOW transaction_isolation") == "repeatable read"
        assert await conn.fetchval("SHOW transaction_read_only") == "on"
        with pytest.raises(asyncpg.ReadOnlySQLTransactionError) as refused:
            async with conn.transaction():
                await conn.execute("UPDATE items SET data = '{}'::jsonb")
        assert refused.value.sqlstate == "25006"
        raise ValueError("comparison failed after reading the catalog")

    monkeypatch.setattr(seed_content, "world_calendar_changes", compare)
    monkeypatch.setattr(sys, "argv", ["content_release.py", "plan", str(artifact)])
    conn = await asyncpg.connect(dsn)
    try:
        before = await snapshot(conn)
        assert await asyncio.to_thread(content_release.main) == 1
        captured = capsys.readouterr()
        assert "comparison failed after reading the catalog" in captured.err
        assert "Catalog changes:" not in captured.out
        assert await snapshot(conn) == before
    finally:
        await conn.close()


async def test_invalid_artifact_and_unmigrated_world_refuse_by_name(
    world: tuple[Path, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    content, dsn = world
    artifact = release(content, tmp_path / "valid.json")
    corrupted = json.loads(artifact.read_text())
    corrupted["catalogs"]["locations.json"][0]["description"] = "Tampered."
    tampered = tmp_path / "tampered.json"
    tampered.write_text(json.dumps(corrupted))
    result = plan_command(tampered)
    assert result.returncode != 0
    assert f"content release hash mismatch: expected {corrupted['hash']}, actual " in result.stderr
    conn = await asyncpg.connect(dsn)
    try:
        await conn.execute("ALTER TABLE content_releases RENAME TO unavailable_content_releases")
        before = await snapshot(conn)
        result = plan_command(artifact)
        assert result.returncode != 0
        assert "content_releases table is missing" in result.stderr
        assert await snapshot(conn) == before
    finally:
        await conn.close()
    monkeypatch.setenv("DATABASE_URL", "postgres://operator:hunter2/x@host:5432/world")
    result = plan_command(artifact)
    assert result.returncode != 0
    assert "percent-encode reserved characters in the password" in result.stderr and "hunter2" not in result.stderr


async def test_live_references_and_hypothetical_cascades(world: tuple[Path, str], tmp_path: Path) -> None:
    content, dsn = world
    retired = {
        "locations": "fixture_plan_cove",
        "spells": "fixture_plan_spell",
        "archetype_abilities": "warrior_plan_ability",
        "mentor_variants": "fixture_plan_variant",
    }
    originals = {table: read_catalog(content, table) for table in retired}
    for table, identity in retired.items():
        row = originals[table][0].copy()
        row["id"] = identity
        if table == "locations":
            row.update(exits={}, map_position=dict(row["map_position"], x=97))
        elif table == "mentor_variants":
            row["ability_id"] = retired["archetype_abilities"]
        write_catalog(content, table, [*originals[table], row])
    await seed_content.main()
    for table, rows in originals.items():
        write_catalog(content, table, rows)

    targets = {
        "item": "items",
        "npc": "npcs",
        "god": "gods",
        "archetype": "archetypes",
        "race": "racial_resonance_bonuses",
        "culture": "cultures",
        "companion": "companions",
        "recipe": "recipes",
        "errand": "errand_templates",
        "faction": "factions",
        "training_type": "training_activity_types",
        "program": "training_programs",
    }
    keys = seed_policy.PK_COLUMN
    ids = {key: read_catalog(content, table)[0][keys.get(table, "id")] for key, table in targets.items()}
    ids.update(
        location=retired["locations"],
        spell=retired["spells"],
        ability=retired["archetype_abilities"],
        variant=retired["mentor_variants"],
        other_location=originals["locations"][0]["id"],
        other_training_type=read_catalog(content, "training_activity_types")[1]["id"],
        other_spell="arcane_magic_missile",
    )
    targets["other_spell"] = "spells"
    merchants = [row["id"] for row in read_catalog(content, "npcs") if row["inventory_pool"]][:5]
    artifact = release(content, tmp_path / "player-impact.json")
    conn = await asyncpg.connect(dsn)
    try:
        for key, table in targets.items():
            await conn.execute(
                f"""UPDATE {table} SET data = data || '{{"preview_probe":true}}' WHERE {keys.get(table, "id")} = $1""",
                ids[key],
            )
        await conn.execute("UPDATE npcs SET data = data || '{\"preview_probe\":true}' WHERE id = ANY($1)", merchants)
        state = PlanState(conn)
        await state.player_fields(ids)
        await state.inventory(ids["item"], ids["npc"], read_catalog(content, "items")[1]["id"])
        await state.relationships(ids)
        await state.abilities(ids)
        await state.activities(ids)
        await state.training(ids)
        await state.merchant(ids["item"], merchants)

        result = plan_command(artifact)
        assert result.returncode == 0, result.stderr
        assert "Production seed would refuse" not in result.stdout
        for entity in state.rows:
            state.assert_impact(result.stdout, entity)

        for table in ("spells", "archetype_abilities", "mentor_variants"):
            entity = retired[table]
            before = await snapshot(conn)
            tx = conn.transaction()
            await tx.start()
            try:
                await conn.execute(f"DELETE FROM {table} WHERE id = $1", entity)
                after = await snapshot(conn)
            finally:
                await tx.rollback()
            lost = {
                name: len(before[name]) - len(after[name])
                for name in before
                if name != table and before[name] != after[name]
            }
            assert lost
            breakdown = ", ".join(f"{name}: {count}" for name, count in sorted(lost.items()))
            assert f"  {entity}: retired (absent, kept) | " in result.stdout
            line = next(line for line in result.stdout.splitlines() if line.startswith(f"  {entity}: "))
            assert (
                f"{line}\n    Deleting would cascade to {sum(lost.values())} player rows ({breakdown})."
                in result.stdout
            )
        assert f"  {ids['other_spell']}: changed [preview_probe]" in result.stdout
        assert result.stdout.count("Deleting would cascade") == 3
    finally:
        await conn.close()


def test_quest_plan_names_affected_players_and_passed_stage_choices(
    harness, quest_walk, quest_pack, tmp_path: Path
) -> None:
    from acceptance.quest_edit_walk import QUEST, reseed, step
    from acceptance.test_quest_live_edit import other_player, quest_editor, start_at

    current = quest_walk
    (first, origin, removed, detour, skip, unanswered), write = quest_editor(quest_pack)
    detour["when_passed"] = "play"
    skip["when_passed"] = "skip"
    play = dict(detour, id="fixture_plan_side_round")

    async def walk() -> None:
        write(first, origin, removed)
        await reseed()
        later = await other_player(harness)
        also_behind = await other_player(harness)
        await start_at(current, 1)
        await start_at(also_behind, 1)
        await start_at(later, 2)
        write(first, detour, origin, removed)
        await reseed()
        assert (await step(current, 2))["objective"] == detour["objective"]
        first["objective"] = "Listen for the first bell."
        origin["objective"] = "Listen for the second bell."
        write(first, play, skip, unanswered, detour, origin)

        artifact = release(quest_pack.parent, tmp_path / "quest-edit.json")
        result = plan_command(artifact)
        assert result.returncode == 0, result.stderr
        assert "quest stage edit refusal:" in result.stdout
        assert f"{QUEST}/{removed['id']}: removed (1 player)" in result.stdout
        assert f"{QUEST}/{unanswered['id']}: unanswered (2 players)" in result.stdout
        assert f"{QUEST}/{play['id']}: play (2 players)" in result.stdout
        assert f"{QUEST}/{skip['id']}: skip (2 players)" in result.stdout
        players = ", ".join(sorted((current.player, later.player, also_behind.player)))
        assert f"{QUEST}/{removed['id']}: players (1) [{later.player}] | rows [player_quests: 1]" in result.stdout
        for stage in (first, origin):
            assert f"{QUEST}/{stage['id']}: players (3) [{players}] | rows [player_quests: 3]" in result.stdout
        assert f"  {QUEST}: changed [" in result.stdout

    harness.run_sync(walk())
