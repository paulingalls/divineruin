"""Repository launches and committed media readers, separate from sandbox delivery."""

import ast
import json
import re
from collections import Counter
from copy import deepcopy
from functools import cache
from pathlib import Path, PurePosixPath

from pack_selection import file_pack
from proof_content_sql import media_asset_keys
from proof_family_selection import first_reader
from proof_source_cache import source_ast, source_text

SQL_FUNCTION = re.compile(
    r"\bCREATE\s+(?:OR\s+REPLACE\s+)?FUNCTION\s+"
    r"(?:[a-z_][a-z_0-9]*\.)?([a-z_][a-z_0-9]*)\s*\(",
    re.IGNORECASE,
)
ACCEPTANCE = "apps/agent/tests/acceptance/"
LAUNCH_CALLS = json.loads(source_text("scripts/proof-launch-calls.json"))
LAUNCHES = {
    module: sorted({root for site in sites for root in site["roots"]})
    for module, sites in LAUNCH_CALLS.items()
    if any(site["roots"] for site in sites)
}
CALLS = {
    "subprocess.run",
    "subprocess.Popen",
    "subprocess.call",
    "subprocess.check_call",
    "subprocess.check_output",
    "asyncio.create_subprocess_shell",
    "os.system",
    "asyncio.create_subprocess_exec",
    "importlib.util.spec_from_file_location",
    "runpy.run_path",
}
FULL_KEY = (
    "**/uv.lock",
    "**/bun.lock",
    "**/pyproject.toml",
    "**/.python-version",
    "**/package.json",
    "**/tsconfig.json",
    "**/bunfig.toml",
    "docker-compose.yml",
    "scripts/proof-acceptance-stack.sh",
    "scripts/proof_acceptance_stack.py",
)
# Preserve the existing full-key configuration memberships independently of source selection.
CONFIG = [
    "apps/mobile/tsconfig.json",
    "apps/mobile/package.json",
    "apps/mobile/bunfig.toml",
    "apps/server/package.json",
    "apps/server/tsconfig.json",
    "apps/server/bunfig.toml",
    "packages/shared/package.json",
    "packages/shared/tsconfig.json",
    "$bun-config",
]


def agent_environment(run):
    # Linked environments belong to the checkout, not the sandbox. Only uv may
    # decide whether their installed distributions satisfy this tree's lock.
    return (
        "export PYTHONDONTWRITEBYTECODE=1; "
        "if ! uv sync --check --frozen --project apps/agent; then "
        "if [ -L apps/agent/.venv ]; then unlink apps/agent/.venv || exit; fi; "
        "uv sync --frozen --project apps/agent || exit; fi; "
        f"export UV_NO_SYNC=1; {run}"
    )


@cache
def calls(path):
    nodes = list(ast.walk(source_ast(path)))
    alias = {a.asname: a.name for n in nodes if isinstance(n, ast.Import) for a in n.names if a.asname}
    names = {f"{n.module}.{a.name}" for n in nodes if isinstance(n, ast.ImportFrom) for a in n.names}
    for n in nodes:
        if isinstance(n, ast.Call):
            head, dot, rest = ast.unparse(n.func).partition(".")
            names.add(alias.get(head, head) + dot + rest)
    return names & CALLS


def target_bindings(call, tree):
    # Launch targets may be assembled outside the call (cwd, eval script, command path).
    expressions = [*call.args, *(k.value for k in call.keywords if k.arg == "cwd")]
    names = {n.id for expression in expressions for n in ast.walk(expression) if isinstance(n, ast.Name)}
    bindings = set()
    pending = list(names)
    assignments = [
        n for n in ast.walk(tree) if isinstance(n, (ast.Assign, ast.AnnAssign, ast.AugAssign)) and n.value is not None
    ]
    while pending:
        name = pending.pop()
        for node in assignments:
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if not any(isinstance(n, ast.Name) and n.id == name for t in targets for n in ast.walk(t)):
                continue
            bindings.add(ast.unparse(node))
            dependencies = {n.id for n in ast.walk(node.value) if isinstance(n, ast.Name)}
            pending.extend(dependencies - names)
            names.update(dependencies)
    return tuple(sorted(bindings))


@cache
def launch_sites(path):
    tree = deepcopy(source_ast(path))
    aliases = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            aliases.update({a.asname or a.name: a.name for a in node.names})
        elif isinstance(node, ast.ImportFrom):
            aliases.update({a.asname or a.name: f"{node.module}.{a.name}" for a in node.names})
    sites = Counter()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        head, dot, rest = ast.unparse(node.func).partition(".")
        name = aliases.get(head, head) + dot + rest
        if name in CALLS:
            node.func = ast.parse(name, mode="eval").body
            sites[(ast.unparse(node), target_bindings(node, tree))] += 1
    return sites


def audit_launches(modules):
    for module in sorted(modules):
        actual = launch_sites(module)
        declarations = LAUNCH_CALLS.get(module, [])
        for site in declarations:
            if not site["reason"] or any(not Path(root).is_file() for root in site["roots"]):
                raise ValueError(f"{module}: invalid launch classification: {site}")
        expected = Counter((site["call"], tuple(site["bindings"])) for site in declarations)
        if extra := actual - expected:
            raise ValueError(f"unclassified repository launch/load: {module}: {dict(extra)}")
        if missing := expected - actual:
            raise ValueError(f"{module}: stale launch classification: {dict(missing)}")


def runtime_inputs(inventory, runtime):
    node_respawn = ACCEPTANCE + "test_node_respawn.py"
    world_loop = ACCEPTANCE + "test_world_loop.py"
    world_runbook = ACCEPTANCE + "test_ops_world_tick_runbook.py"
    corruption_creep = ACCEPTANCE + "test_corruption_creep.py"
    world_time = ACCEPTANCE + "test_world_pass_time.py"
    seed_atomic = ACCEPTANCE + "test_seed_atomic.py"
    release_rollback = ACCEPTANCE + "test_release_rollback.py"
    market_days = ACCEPTANCE + "test_market_days.py"
    market_prices = ACCEPTANCE + "test_market_prices.py"
    market_talk = ACCEPTANCE + "test_market_talk.py"
    event_readers = {
        ACCEPTANCE + "test_event_triggers.py",
        ACCEPTANCE + "test_event_session_entry.py",
        ACCEPTANCE + "test_release_snapshot.py",
    }
    market_readers = {market_days, market_prices, world_runbook}
    fixture_world = market_readers | {world_loop, corruption_creep}
    shipped_world = {node_respawn, world_time}
    production_world = fixture_world | shipped_world
    weather_scenes = ACCEPTANCE + "test_weather_scenes.py"
    npc_hours = ACCEPTANCE + "test_npc_hours.py"
    session_clock = ACCEPTANCE + "test_session_clock.py"
    readers = {
        "games/fixture/content/events.json": {seed_atomic, release_rollback} | fixture_world | event_readers,
        "games/fixture/content/regions.json": fixture_world | {seed_atomic, weather_scenes, npc_hours},
        "games/fixture/content/items.json": {seed_atomic, release_rollback, market_prices},
        "games/fixture/content/inventory_pools.json": {seed_atomic, market_prices},
        "games/fixture/content/locations.json": {market_prices, weather_scenes, corruption_creep},
        "schema/region.schema.json": {seed_atomic, release_rollback} | production_world,
        "schema/event.schema.json": {seed_atomic, release_rollback, market_talk} | production_world | event_readers,
        "games/divineruin/content/world_clock.json": shipped_world | {market_talk, session_clock},
        "games/divineruin/content/events.json": shipped_world | {market_talk},
        "games/divineruin/content/regions.json": shipped_world | {market_talk, session_clock},
        "games/divineruin/content/locations.json": shipped_world | {market_talk, session_clock},
        "games/divineruin/content/gathering_nodes.json": shipped_world,
        "games/fixture/content/world_clock.json": fixture_world | {weather_scenes},
        "games/fixture/content/gathering_nodes.json": fixture_world,
        "scripts/migrations/001_initial_schema.sql": production_world,
        "scripts/migrations/118_world_tick_watermarks.sql": production_world,
        "scripts/migrations/125_event_occurrences.sql": event_readers,
        "scripts/migrations/122_market_events.sql": production_world | {market_talk},
        "schema/wire/game_event.schema.json": {"apps/agent/event_types.py"},
        "schema/wire/events/world.schema.json": {"apps/agent/aethos_clock.py"},
        "schema/wire/player_hints.schema.json": {"apps/agent/event_types.py"},
    }
    audit_launches({module for meta in inventory.values() for module in meta["closure"] if module.endswith(".py")})
    for module, roots in LAUNCHES.items():
        paths = set().union(*(set(runtime[root]) for root in roots))
        for path in paths:
            # Fixtures call seed(), but only main() launches the Bun validators.
            callers = {
                node_respawn,
                market_days,
                market_prices,
                world_runbook,
                world_loop,
                corruption_creep,
                ACCEPTANCE + "test_quest_hints_seed.py",
                ACCEPTANCE + "test_seed_atomic.py",
                ACCEPTANCE + "test_seed_media.py",
                ACCEPTANCE + "test_seed_reseed_rollback.py",
                ACCEPTANCE + "test_seed_production_atomic.py",
                ACCEPTANCE + "test_epoch_guard.py",
                ACCEPTANCE + "test_seed_voice_replacement.py",
                ACCEPTANCE + "test_pack_voice_session.py",
                ACCEPTANCE + "test_spoken_pronunciation.py",
                ACCEPTANCE + "test_creature_catalog.py",
                ACCEPTANCE + "test_fixture_pack.py",
                ACCEPTANCE + "test_seed_content_cache.py",
                ACCEPTANCE + "test_content_release.py",
                ACCEPTANCE + "test_release_rollback.py",
                ACCEPTANCE + "test_rollback_media.py",
                ACCEPTANCE + "test_session_versions.py",
                ACCEPTANCE + "release_snapshot_fixtures.py",
                ACCEPTANCE + "test_content_plan.py",
                ACCEPTANCE + "test_content_removal.py",
                ACCEPTANCE + "test_content_removal_races.py",
                ACCEPTANCE + "test_traveling_merchant_seed.py",
            }
            if module == "scripts/seed_catalogs.py":
                modules = callers
            elif module == ACCEPTANCE + "release_snapshot_fixtures.py":
                modules = {ACCEPTANCE + "test_release_snapshot.py"} | fixture_world
            elif module == ACCEPTANCE + "quest_marker_walk.py":
                modules = {meta["path"] for meta in inventory.values() if module in meta["closure"]}
            else:
                modules = {module}
            readers.setdefault(path, set()).update(modules)
    readers.setdefault("games/divineruin/content/creatures.json", set()).update(
        {
            ACCEPTANCE + "test_seed_atomic.py",
            ACCEPTANCE + "test_fixture_pack.py",
        }
    )
    for path in (
        "apps/agent/still_registration.py",
        "apps/agent/still_action_contracts.py",
    ):
        readers.setdefault(path, set()).add(ACCEPTANCE + "test_fixture_pack.py")
    readers.setdefault("schema/vocabulary.schema.json", set()).update(
        {
            ACCEPTANCE + "test_catalog_runtime_admission.py",
            ACCEPTANCE + "test_creature_catalog_admission.py",
        }
    )
    for path in (
        "apps/server/src/index.ts",
        "apps/server/src/inventory-api.ts",
        "apps/server/src/inventory_snapshot.ts",
    ):
        readers.setdefault(path, set()).add(ACCEPTANCE + "test_inventory_snapshot_surfaces.py")
    for path in (
        "apps/agent/errand_tools.py",
        "apps/server/src/activity_create.ts",
        "apps/server/src/assigned_companion.ts",
        "apps/server/src/index.ts",
    ):
        readers.setdefault(path, set()).add(ACCEPTANCE + "test_errand_dispatch_e2e.py")
    for path in (
        "apps/server/src/activity_create.ts",
        "apps/server/src/assigned_companion.ts",
        "apps/server/src/catchup.ts",
        "apps/server/src/index.ts",
    ):
        readers.setdefault(path, set()).add(ACCEPTANCE + "test_assigned_companion_guards.py")
    for path in (
        "apps/agent/crafting_tools.py",
        "apps/server/src/activity-templates-api.ts",
    ):
        readers.setdefault(path, set()).add(ACCEPTANCE + "test_crafting_resolution_gate_e2e.py")
    for path in ("apps/server/src/activity_create.ts", "apps/server/src/recipes.ts"):
        readers.setdefault(path, set()).update(
            ACCEPTANCE + name
            for name in (
                "test_artificer_slot_e2e.py",
                "test_async_activity_shape_e2e.py",
                "test_common_bond_crafting.py",
                "test_craft_blessing_guards.py",
                "test_crafting_resolution_gate_e2e.py",
                "test_m52_workspace_resolution_capstone.py",
                "test_rest_hp_ceiling.py",
                "test_story_007_capstone.py",
            )
        )
    for path in (
        "apps/server/src/activities.ts",
        "apps/server/src/activity-templates-api.ts",
        "apps/server/src/catchup.ts",
        "apps/server/src/catchup_items.ts",
        "apps/server/src/content-schema.ts",
    ):
        readers.setdefault(path, set()).add(ACCEPTANCE + "test_async_activity_shape_e2e.py")
    for path in (
        "apps/server/src/activities.ts",
        "apps/server/src/catchup.ts",
        "apps/server/src/content-schema.ts",
    ):
        readers[path].add(ACCEPTANCE + "test_idle_activity_shape_e2e.py")
    readers["apps/server/src/activities.ts"].update(
        ACCEPTANCE + name for name in ("test_crafted_decision_voice.py", "test_crafted_sale_guards.py")
    )
    readers.setdefault("apps/server/src/character.ts", set()).update(
        ACCEPTANCE + name for name in ("test_common_bond_crafting.py", "test_rest_hp_ceiling.py")
    )
    for path in (
        "apps/server/src/activity_create.ts",
        "apps/server/src/activity-templates-api.ts",
        "apps/server/src/activity_templates.ts",
        "apps/server/src/catchup.ts",
        "apps/server/src/content-schema.ts",
        "apps/server/src/training_activity_row.ts",
        "apps/server/src/training_state_machine.ts",
    ):
        readers.setdefault(path, set()).add(ACCEPTANCE + "test_training_activity_shape_e2e.py")
    for path in (
        "apps/server/src/activity_create.ts",
        "apps/server/src/activity-templates-api.ts",
        "apps/server/src/activity_templates.ts",
        "apps/server/src/training_state_machine.ts",
    ):
        readers[path].add(ACCEPTANCE + "test_training_catalog_cycle.py")
    for path in (
        "apps/server/src/activity_create.ts",
        "apps/server/src/activity-templates-api.ts",
        "apps/server/src/index.ts",
        "apps/server/src/player_spell_tiers.ts",
    ):
        readers.setdefault(path, set()).add(ACCEPTANCE + "test_spell_tier_projection_e2e.py")
    for path in (
        "apps/server/src/activity_create.ts",
        "apps/server/src/assigned_companion.ts",
        "apps/server/src/catchup.ts",
        "apps/server/src/companion_chatter.ts",
    ):
        readers[path].add(ACCEPTANCE + "test_companion_refusal.py")
        readers[path].add(ACCEPTANCE + "test_companion_reinvitation.py")
    for path in (
        "apps/server/src/assigned_companion.ts",
        "apps/server/src/catchup.ts",
        "apps/server/src/companion_chatter.ts",
    ):
        readers.setdefault(path, set()).add(ACCEPTANCE + "test_pack_selection.py")
    media = {
        str(p)
        for root in ("apps/mobile/assets", "apps/audio", "assets", "games/divineruin/media", "games/fixture/media")
        for p in Path(root).rglob("*")
        if p.is_file() and not any(x.startswith(".") for x in p.parts)
    }
    for path in media:
        modules = readers.setdefault(path, set())
        if path.startswith("games/divineruin/media/sounds/"):
            modules.add(ACCEPTANCE + "test_m22_audio_completeness_capstone.py")
            if path.startswith("games/divineruin/media/sounds/soundscapes/"):
                modules.add(ACCEPTANCE + "test_every_place_sounds.py")
        if path.startswith("apps/mobile/assets/sounds/"):
            modules.add(ACCEPTANCE + "test_m22_audio_completeness_capstone.py")
            if Path(path).parent == Path("apps/mobile/assets/sounds"):
                modules.update(
                    {
                        ACCEPTANCE + "test_m17_spell_sfx_capstone.py",
                        "apps/agent/action_sound_content.py",
                    }
                )
            if path.startswith("apps/mobile/assets/sounds/soundscapes/"):
                modules.add(ACCEPTANCE + "test_every_place_sounds.py")
            if path.startswith("apps/mobile/assets/sounds/textures/"):
                modules.add("apps/agent/action_sound_content.py")
        if path == "assets/audio/prologue.mp3":
            modules.update({"apps/agent/prologue.py", ACCEPTANCE + "test_seed_media.py"})
        if path.startswith("assets/images/"):
            modules.update(
                module
                for module, roots in LAUNCHES.items()
                if any("apps/server/src/image-dir.ts" in runtime[root] for root in roots)
            )
    return {p: m for p, m in readers.items() if m and not any(PurePosixPath(p).full_match(g) for g in FULL_KEY)}


def migration_readers(reached, runtime_readers):
    product = {
        path: source_text(path)
        for path in reached | runtime_readers.keys()
        if (path.startswith("apps/agent/") and "/tests/" not in path and path.endswith(".py"))
        or (path.startswith("apps/server/src/") and path.endswith(".ts"))
    }
    for path in sorted(Path("scripts/migrations").glob("*.sql")):
        functions = SQL_FUNCTION.findall(source_text(str(path)))
        if not functions:
            continue
        call = re.compile(r"\b(?:" + "|".join(functions) + r")\s*\(", re.IGNORECASE)
        callers = {source for source, text in product.items() if call.search(text)}
        if callers:
            indirect = set().union(*(runtime_readers.get(source, set()) for source in callers))
            yield str(path), (callers & reached) | indirect


def assign_runtime(tasks, inventory, runtime):
    readers = runtime_inputs(inventory, runtime)
    reached = set().union(*({m["path"]} | m["closure"] for m in inventory.values()))
    migrations = dict(migration_readers(reached, readers))
    for path, modules in (*sorted(readers.items()), *migrations.items()):
        if stale := modules - reached:
            raise ValueError(f"{path}: named reader reaches no task: {sorted(stale)}")
        direct = {t for t, m in inventory.items() if m["path"] in modules}
        reaching = {t for t, m in inventory.items() if modules & m["closure"]}
        selected = set(direct)
        if path in migrations:
            selected.update(t for t in reaching if modules.intersection(tasks[t]["keyed"]))
        # Image bytes are read on endpoint calls; Expo owns that path, not each server-testing family.
        if path.startswith("assets/images/"):
            reaching = set()
        for family in {inventory[t]["family"] for t in reaching}:
            members = {t for t in reaching if inventory[t]["family"] == family}
            if not selected & members:
                preferred = {t for t in members if modules & inventory[t]["preferred"]}
                selected.add(first_reader(inventory, preferred or members))
        for task in selected:
            tasks[task]["keyed"].append(path)
            tasks[task]["inputs"].append(path)
    for task, meta in inventory.items():
        if meta["family"] == "catalog-seeding":
            tasks[task]["keyed"].append(media_asset_keys(file_pack(Path(meta["path"]))))
    return set(readers) | migrations.keys()
