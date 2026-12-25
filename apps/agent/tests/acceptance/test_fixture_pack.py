"""A selected engine fixture reaches catalogs and seeded runtime readers."""

import asyncio
import json
import sys
from pathlib import Path
from uuid import uuid4

import pytest
from acceptance.catalog_row_corruption import corrupt_row
from acceptance.combat_harness_helpers import mock_combat_agent_factory as mock_combat_agent_factory
from acceptance.gnasher_harness import GnasherHarness
from acceptance.pack_recognizers import session_keyterms
from acceptance.release_snapshot_fixtures import authored_release as authored_release
from acceptance.seeds import _set_race
from acceptance.still_action_exemplar import shipped_rejection
from acceptance.test_creature_catalog import seed_content
from db_reset import reset_db_globals
from pack_files import pack_file
from quest_fixtures import stored_quest_progress
from sample_fixtures import make_context, published_payloads

import combat_agent
import db
import db_activity_queries
import db_mutations
import db_queries
import db_relationship_queries
import event_types as E
import prompt_world
import scene_encounter_registry
from activate_tools import activate
from archetypes import get_archetype_chassis
from check_tools import check
from choice_tools import select
from creation_tools import push_creation_cards
from db_content_queries import get_all_locations, get_location
from movement_tools import move_player
from scene_encounter_registry_catalog import load_scene_encounters
from session_data import CreationState
from world_cultures import get_starting_location
from world_regions import region_ids


async def test_fixture_creature_rules_import_without_still():
    program = """
import json
import sys
from pathlib import Path

sys.path.insert(0, sys.argv[1])
from creature_schema import validate_creature_stat_block
from encounter_family_content import admit_family_content, parse_encounter_families, read_creature_rules

content = Path(sys.argv[2]).parent

def read(name):
    return json.loads((content / name).read_text())

mapping = parse_encounter_families(read("encounter_families.json"))
rows = read("creatures.json")
rules, _, _ = admit_family_content(
    mapping,
    {row["id"]: row for row in rows},
    {row["id"]: row for row in read("encounter_templates.json")},
)
assert rules.keys() == mapping.keys() and rules
loot_ids = {row["id"] for row in read("loot_tables.json")}
region_ids = {row["id"] for row in read("regions.json")}
assert rows
for row in rows:
    problems = validate_creature_stat_block(row, loot_ids=loot_ids, regions_allowed=region_ids, family_rules=rules)
    assert problems == [], (row["id"], problems)

import creature_combat

assert callable(creature_combat.translate_creature)
loaded = sorted(name for name in sys.modules if name.startswith("still_"))
assert not loaded, loaded

from world_schema import row_errors

action = json.loads(sys.argv[3])
row = next(row for row in rows if row["id"] == "hollow_shade")
row["actives"] = [action]
assert row_errors("creatures", row) == []
facts = dict(loot_ids=loot_ids, regions_allowed=region_ids)
[problem] = validate_creature_stat_block(row, **facts, family_rules=rules)
assert "unknown kind 'rejection'" in problem, problem
with_still = read_creature_rules({**mapping, "still": "still_registration"})
problems = validate_creature_stat_block(row, **facts, family_rules=with_still)
assert problems == [], problems
row["actives"] = [{**action, "dc": 0}]
problems = validate_creature_stat_block(row, **facts, family_rules=with_still)
assert problems == ["actives[0].dc: invalid"], problems
"""
    child = await asyncio.create_subprocess_exec(
        sys.executable,
        "-I",
        "-c",
        program,
        str(Path(__file__).resolve().parents[2]),
        str(pack_file("encounter_families.json")),
        json.dumps(shipped_rejection()),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    output, _ = await child.communicate()
    assert child.returncode == 0, output.decode()


async def test_fixture_agent_startup_loads_only_registered_families(reset_db_pool: str) -> None:
    startup_program = """
import ast
import asyncio
import importlib
import json
import os
import sys
from pathlib import Path

source = Path(sys.argv[1])
fixture = source.parents[1] / "games/fixture"
assert Path(os.environ["GAME_PACK_DIR"]).resolve() == fixture
sys.path.insert(0, str(source))

import agent
import db
from encounter_registry import installed_families
from production_preflight import load_catalogs
from world_regions import region_ids

async def check_startup():
    try:
        await load_catalogs("agent")

        # The room entrypoint and tool bodies defer imports until a session uses them.
        entrypoint = ast.parse(Path(agent.__file__).read_text())
        imports = {
            alias.name.split(".")[0]
            for node in ast.walk(entrypoint) if isinstance(node, ast.Import)
            for alias in node.names
        } | {
            node.module.split(".")[0]
            for node in ast.walk(entrypoint)
            if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module
        }
        for name in sorted(imports):
            if (source / f"{name}.py").is_file():
                importlib.import_module(name)
        tool_agents = [importlib.import_module(path.stem) for path in sorted(source.glob("*_agent.py"))]
        for collection in (
            "EXPLORATION_TOOLS", "COMBAT_AGENT_TOOLS", "DISPATCH_TOOLS",
            "GUIDED_SCENE_TOOLS", "BLACKSMITH_TOOLS", "MERCHANT_TOOLS", "CREATION_TOOLS",
        ):
            assert any(getattr(module, collection, ()) for module in tool_agents), collection

        registered = {family.key for family in installed_families()}
        manifest = json.loads((fixture / "content/encounter_families.json").read_text())
        assert registered == manifest.keys(), registered
        assert {"architect", "choir"} <= registered, registered
        assert {"architect_registration", "choir_registration"} <= sys.modules.keys()
        assert "fixture_isle" in region_ids() and "greyvale" not in region_ids()

        loaded = sorted(name for name in sys.modules if name.startswith("still_"))
        assert not loaded, loaded
    finally:
        await db.close_all()

asyncio.run(check_startup())
"""
    child = await asyncio.create_subprocess_exec(
        sys.executable,
        "-I",
        "-c",
        startup_program,
        str(Path(__file__).resolve().parents[2]),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    output, _ = await child.communicate()
    if child.returncode != 0:
        pytest.fail(output.decode().replace(reset_db_pool, "<database URL>"), pytrace=False)


async def test_selected_pack_recognizers_use_hints(fixture_pack: object, monkeypatch: pytest.MonkeyPatch) -> None:
    await session_keyterms(monkeypatch)


async def test_selected_pack_reaches_runtime_catalogs(fixture_pack: object) -> None:
    context = make_context()
    context.userdata.creation_state = CreationState()
    classes = json.loads(await push_creation_cards(context, "class"))
    deities = json.loads(await push_creation_cards(context, "deity"))
    assert [option["id"] for option in classes["options"]] == ["warrior", "rogue", "mage"]
    assert [option["id"] for option in deities["options"]] == ["kaelen"]
    assert get_archetype_chassis("mage").veil_ward is not None
    assert "fixture_isle" in region_ids()
    assert "greyvale" not in region_ids()
    assert get_starting_location("fixture_tidemenders") == "fixture_quay"
    exploration = prompt_world.prompts().exploration
    assert "The Bell of Spindle Isle" in exploration
    assert "[FIXTURE_BRINDLE, divine]" in exploration
    assert "describe the exits naturally in your DM voice." in exploration
    assert "When move_player returns blocked: true, narrate the obstruction dramatically." in exploration
    assert "call move_player for each step. Compress intermediate locations" in exploration


async def test_selected_pack_seeds_location_reader(
    fixture_pack: object, fresh_migrated_db: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DATABASE_URL", fresh_migrated_db)
    monkeypatch.setenv("CONTENT_CACHE_PREFIX", f"fixture-pack:{uuid4()}:")
    monkeypatch.setenv("SEED_PRODUCTION", "0")
    await reset_db_globals()
    try:
        await seed_content.main()
        locations = await get_all_locations()
        cave = locations["fixture_cave"]
        assert cave["corruption_level"] == 2
        assert cave["exits"]["up"]["destination"] == "fixture_path"
        assert await get_location("fixture_cave") == cave
        assert await get_location("accord_market_square") is None
    finally:
        await db.close_all()


async def test_fixture_combat_completes_without_scene_roles(reset_db_pool: str) -> None:
    await load_scene_encounters()
    assert scene_encounter_registry.installed() == {}
    fight = GnasherHarness()
    try:
        await fight.prepare((3,), companion=None, location="fixture_cave")
        entry = await fight.command("enter_mode", {"mode": "combat", "encounter_id": "fixture_bell_encounter"})
        state = await fight.reload()
        await fight.command(
            "declare_phase",
            {"declarations": [{"kind": "defend", "actor_id": actor.id, "reshape": []} for actor in state.participants]},
        )
        receipts = [entry]
        for _ in range(4):
            receipts.append(await fight.command("resolve_phase", {}))
            if (await fight.reload()).round_number > state.round_number:
                break
        assert (await fight.reload()).round_number == state.round_number + 1
        end = await fight.command("end_combat", {"outcome": "fled"})
        assert end["scene_encounters"] == {}
        assert "first_episode" not in end
        receipts.append(end)
        assert all("scene_residue" not in receipt for receipt in receipts)
        assert await db_mutations.load_combat_state(state.combat_id) is None
        assert (
            await fight.pool.fetchval("SELECT count(*) FROM public.scene_state WHERE player_id=$1", fight.players[0])
            == 0
        )
    finally:
        await fight.close()


async def test_fixture_combat_refuses_unregistered_rejection(reset_db_pool: str) -> None:
    fight = GnasherHarness()
    try:
        await fight.prepare((3,), companion=None, location="fixture_cave")
        count = await fight.pool.fetchval("SELECT count(*) FROM combat_instances")
        async with corrupt_row(reset_db_pool, "creatures", "hollow_shade", "/actives", [shipped_rejection()]):
            refusal = await fight.command(
                "enter_mode", {"mode": "combat", "encounter_id": "fixture_bell_encounter"}, error=True
            )
        assert "hollow_shade" in refusal and "unknown kind 'rejection'" in refusal
        assert fight.sd.combat_state is None and not fight.sd.in_combat
        assert await fight.pool.fetchval("SELECT count(*) FROM combat_instances") == count
        assert all(
            event["type"] not in (E.COMBAT_UI_UPDATE, E.COMBAT_STARTED) for event in published_payloads(fight.sd.room)
        )
    finally:
        await fight.close()


async def test_unregistered_inner_fire_leaves_fixture_combat_loadable(reset_db_pool: str) -> None:
    fight = GnasherHarness()
    try:
        await fight.prepare((3,), companion=None, location="fixture_cave", tools=(activate,))
        await _set_race(fight.pool, fight.players[0], "draethar")
        await fight.command("enter_mode", {"mode": "combat", "encounter_id": "fixture_bell_encounter"})
        before = (await fight.reload()).to_dict()
        refusal = await fight.command("activate", {"id": "draethar_inner_fire"}, error=True)
        assert "Inner Fire is unavailable in this game pack." in refusal
        assert (await fight.reload()).to_dict() == before
    finally:
        await fight.close()


async def test_fixture_exploration_keeps_ordinary_discovery_and_choice(reset_db_pool: str, rolls) -> None:
    assert combat_agent.__name__ in sys.modules
    await load_scene_encounters()
    assert scene_encounter_registry.installed() == {}

    walk = GnasherHarness()
    try:
        await walk.prepare((5,), companion=None, location="fixture_quay", tools=(check, select, move_player))
        with rolls({20: [19]}):
            discovery = await walk.command(
                "check",
                {
                    "roll": {
                        "kind": "discover",
                        "skill": "perception",
                        "target": "piling",
                        "synergy_context": "none",
                        "hearing_only": False,
                    }
                },
            )
        assert discovery["element_id"] == "fixture_tide_notches"
        assert "guaranteed_discovery" not in discovery

        choice = await walk.command("select", {"choice_id": "warrior_identity", "option": "warrior_battle_master"})
        assert choice["chosen"] == "warrior_battle_master"

        npc = await walk.command("query_info", {"kind": "npc", "target_id": "fixture_guide"})
        assert npc["name"] == "Neri" and npc["knowledge"] == ["The cave bell hums at low tide."]
        assert "report_action" not in npc

        scene = await walk.command("enter_location", {"location_id": "fixture_quay"})
        assert scene["location"]["id"] == "fixture_quay" and scene["scene_encounters"] == {}
        assert "still" not in scene

        arrival = await walk.command("move_player", {"destination_id": "fixture_path"})
        assert arrival["location"]["id"] == "fixture_path"
        player = await db_queries.get_player(walk.players[0])
        assert player is not None
        assert player["location_id"] == "fixture_path"
        assert player["specialization"] == "warrior_battle_master"
        assert player["flags"]["fixture_tide_notches.discovered"] is True
    finally:
        await walk.close()


@pytest.fixture
def stub_companion_hydrate_io():
    yield


async def test_fixture_session_and_worker_load_no_episode_roles(
    reset_db_pool: str, livekit_server: dict[str, str], tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    from acceptance.first_episode_harness import episode, prepare_persisted_player
    from acceptance.first_episode_settlement_harness import save_rider_state
    from acceptance.first_episode_whisper_harness import Worker, cleanup, observe, set_favor

    import async_worker

    def assert_no_episode_modules() -> None:
        assert not [name for name in sys.modules if name.startswith("first_episode")]

    assert combat_agent.__name__ in sys.modules and async_worker.__name__ in sys.modules
    assert_no_episode_modules()

    async def prepare(player_id: str) -> None:
        await prepare_persisted_player(player_id, location="fixture_quay", companion="fixture_rook")
        await save_rider_state(player_id, closed=True, scene_id="fixture_bell_scene")
        await db_mutations.set_player_quest(
            player_id, "fixture_bell", await stored_quest_progress("fixture_bell", 0, status="active")
        )

    scene_player = f"fixture-scene-{uuid4()}"
    favor_player = f"fixture-favor-{uuid4()}"
    try:
        await prepare_persisted_player(favor_player, beat=0, location="fixture_quay")
        await set_favor(favor_player, 25)
        async with episode(
            livekit_server,
            tmp_path,
            prepare=prepare,
            initial_agent="ExplorationAgent",
            player_id=scene_player,
            preserve=True,
        ) as run:
            sd = run.session.userdata
            assert sd.location_id == "fixture_quay" and sd.background is not None
            assert_no_episode_modules()
            assert await sd.background._rebuild_warm_layer()
            instructions = run.session.current_agent.instructions
            assert isinstance(instructions, str) and "REGISTER — The Cave Bell" in instructions
            assert_no_episode_modules()

        await Worker().poll(caplog)
        assert_no_episode_modules()
        await observe(scene_player, [], pending=[], last=0)
        (whisper,) = await db_activity_queries.get_pending_god_whispers(favor_player)
        await observe(favor_player, [whisper["id"]], pending=[whisper["id"]], last=25)
    finally:
        pool = await db.get_pool()
        await pool.execute("DELETE FROM player_quests WHERE player_id=$1", scene_player)
        await cleanup(scene_player)
        await cleanup(favor_player)


@pytest.mark.parametrize("choice", ["accept", "soft"])
async def test_fixture_opening_meets_companion_before_final_objective(livekit_server, reset_db_pool, tmp_path, choice):
    from acceptance.first_episode_harness import episode, until

    async with episode(livekit_server, tmp_path, preserve=True) as run:
        await run.command("set_creation_choice", {"category": "class", "value": "warrior"})
        await run.command("set_creation_choice", {"category": "name", "value": "Vale"})
        created = await run.command("finalize_character", {})
        assert "A bell rings at the gate" in created["instruction"]
        await until(lambda: run.instructed("then begin A Welcome at the Gate."))
        meeting = await run.command("advance_guided_beat", {"companion_choice": choice})
        assert meeting["objective"]["heading"] == "Listen for the Bell"
        assert "follow its echo" in meeting["objective"]["description"]
        assert run.guided_agent.beat_id == "listen"
        assert ("companion_joined" in meeting) == (choice == "accept")

    async with episode(livekit_server, tmp_path, player_id=run.player_id, initial_agent="GuidedSceneAgent") as resumed:
        assert resumed.guided_agent.beat_id == "listen"
        company = resumed.session.userdata.companion
        assert (company is not None) == (choice == "accept")
        instructions = resumed.guided_agent.instructions
        assert isinstance(instructions, str)
        expected_company = "They are traveling together." if company else "is continuing alone."
        assert expected_company in instructions
        before = company.session_count if company else 0
        result = await resumed.command("advance_guided_beat", {})
        assert result["guided_scene_complete"] is True
        assert "companion_refusal" not in result and "companion_joined" not in result
        assert resumed.session.userdata.companion is company
        if company:
            relationship = await db_relationship_queries.get_companion_relationship(run.player_id, company.id)
            assert relationship is not None and relationship["session_count"] == company.session_count == before == 2


async def test_opening_without_a_meeting_assigns_the_companion_at_its_end(
    livekit_server, fresh_migrated_db, authored_release, tmp_path
):
    from acceptance.first_episode_harness import episode
    from acceptance.release_snapshot_fixtures import apply

    path = authored_release / "scenes.json"
    scenes = json.loads(path.read_text())
    beats = next(row["guided"]["beats"] for row in scenes if row["id"] == "fixture_opening")
    del beats[0]["kind"]
    path.write_text(json.dumps(scenes))
    await apply(fresh_migrated_db)
    async with episode(livekit_server, tmp_path) as run:
        await run.command("set_creation_choice", {"category": "class", "value": "warrior"})
        await run.command("set_creation_choice", {"category": "name", "value": "Vale"})
        await run.command("finalize_character", {})
        assert "companion_joined" not in await run.command("advance_guided_beat", {})
        result = await run.command("advance_guided_beat", {})
        assert result["guided_scene_complete"] is True
        companion = run.session.userdata.companion
        assert companion is not None and result["companion_joined"] == companion.name
        player = await db_queries.get_player(run.player_id)
        assert player is not None and player["flags"]["companion_met"] is True


async def test_pack_without_an_opening_enters_exploration(
    livekit_server, fresh_migrated_db, authored_release, tmp_path
):
    from acceptance.first_episode_harness import episode, until
    from acceptance.release_snapshot_fixtures import apply

    path = authored_release / "prompt_world.json"
    world = json.loads(path.read_text())
    del world["opening_scene_id"]
    path.write_text(json.dumps(world))
    await apply(fresh_migrated_db)
    with prompt_world.cleared_prompt_world():
        async with episode(livekit_server, tmp_path) as run:
            await run.command("set_creation_choice", {"category": "class", "value": "warrior"})
            await run.command("set_creation_choice", {"category": "name", "value": "Vale"})
            result = await run.command("finalize_character", {})
            await until(lambda: type(run.session.current_agent).__name__ != "CreationAgent")
            assert type(run.session.current_agent).__name__ == "ExplorationAgent"
            player = await db_queries.get_player(run.player_id)
            assert player is not None and player["flags"]["companion_met"] is True
            companion = run.session.userdata.companion
            assert companion is not None and companion.id == player["companion"]["assigned_id"]
            pool = await db.get_pool()
            assert not await pool.fetchval(
                "SELECT EXISTS (SELECT FROM public.scene_state WHERE player_id=$1)", run.player_id
            )
            assert "begin exploration" in result["instruction"]
            assert all(packet["sound_name"] != "action_advance_guided_beat" for packet in run.packets(E.PLAY_SOUND))
