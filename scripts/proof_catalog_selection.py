"""Assign catalog and seed inputs to the acceptance tasks that read them."""

from pathlib import Path

from pack_selection import FIXTURE, SHIPPED, content_path
from proof_content_sql import CONTENT_LOADERS, media_asset_keys, seed_tables
from proof_coverage_map import first_reader
from proof_family_selection import SHARED_CONTENT, audit_readers
from proof_source_cache import source_text

SHARED_INPUTS = {
    "scripts/content_world_rows.py",
    "scripts/seed_content.py",
    "scripts/seed_policy.py",
    "scripts/content_holdings.py",
    "scripts/content_removal.py",
    "scripts/release_snapshot.py",
    "scripts/migrations/**",
}
SEED_REPRESENTATIVES = {
    "agent-acceptance:test_greyvale_arc_walk",
    "agent-acceptance:test_seed_content_cache",
}

SERVER_CATALOGS = {
    f"{name}.json"
    for name in (
        "locations",
        "gods",
        "engine_implementations",
        "spells",
        "training_activity_types",
        "training_programs",
        "errand_templates",
        "recipes",
        "items",
        "archetypes",
        "archetype_abilities",
        "mentor_variants",
        "role_archetypes",
        "archetype_milestones",
        "pricing",
    )
}

# A test whose own source names the seed script or the migrations exercises them directly
# (seed atomicity, a migration's backfill), so it keys them beyond the representatives.
DIRECT_MARKERS = dict.fromkeys(SHARED_INPUTS, "seed_content") | {"scripts/migrations/**": "migrations"}


def direct_readers(inventory, source):
    if Path(source).name in SERVER_CATALOGS:
        return {"agent-acceptance:test_content_catalog_endpoint"}
    if Path(source).name == "creation_offer.json":
        return {
            "agent-acceptance:test_catalog_runtime_admission",
            "agent-acceptance:test_first_episode",
            "agent-acceptance:test_weapon_proficiency_equip",
        }
    marker = DIRECT_MARKERS.get(source)
    if marker is None:
        return set()
    return {task for task, meta in inventory.items() if marker in source_text(meta["path"])}


def content_readers(inventory, families, content):
    if not content >= SHARED_CONTENT or not inventory or not inventory.keys() >= SEED_REPRESENTATIVES:
        raise ValueError("empty content/task inventory or missing seed representatives")
    if len(SEED_REPRESENTATIVES) > 2:
        raise ValueError("excessive seed representatives")
    expected = {
        content_path(pack, name)
        for pack in (FIXTURE, SHIPPED)
        for name in (CONTENT_LOADERS.keys() | seed_tables().keys()) - {"players.json"}
    }
    if expected != content - SHARED_CONTENT:
        raise ValueError(f"content loader inventory mismatch: {sorted(expected ^ (content - SHARED_CONTENT))}")
    readers = {}
    for source in content:
        if source in SHARED_CONTENT:
            readers[source] = set()
            continue
        filename = Path(source).name
        roots = CONTENT_LOADERS[filename].copy()
        if filename in seed_tables():
            roots.update(path for path in SHARED_INPUTS if path.endswith(".py"))
        if Path(source).name in SERVER_CATALOGS:
            roots |= {"apps/agent/tests/acceptance/_server.py"}
        if any(not Path(p).is_file() for p in roots):
            raise ValueError(f"{source}: missing behavioral loader: {sorted(roots)}")
        readers[source] = {
            t
            for t, m in inventory.items()
            if source.startswith(m["pack"] + "/")
            and (
                source in m["content_direct"]
                or source in m["content_helper_reads"]
                or (
                    any(Path(p).name == filename for p in families[m["family"]]["reads"])
                    and (roots & m["content_closure"] or source in m["content_literals"] or m["family"] == "mobile-e2e")
                )
            )
        }
    return readers


def seed_readers(inventory, source):
    representatives = SEED_REPRESENTATIVES | {"agent-acceptance:test_pack_selection"}
    candidates = (representatives & inventory.keys()) | direct_readers(inventory, source)
    if source in SHARED_INPUTS:
        return candidates
    return {task for task in candidates if source.startswith(inventory[task]["pack"] + "/")}


def select_content(inventory, families, content):
    assignments = {task: set() for task in inventory}
    readers = content_readers(inventory, families, content)
    for source in content | SHARED_INPUTS:
        reaching = readers.get(source, set())
        selected = seed_readers(inventory, source)
        selected |= {t for t in reaching if source in inventory[t]["content_direct"]}
        if sum(t.startswith("agent-acceptance:") for t in reaching) <= 10:
            selected |= reaching
        else:
            for family in {inventory[t]["family"] for t in reaching}:
                members = {t for t in reaching if inventory[t]["family"] == family}
                if not selected & members:
                    selected.add(first_reader(inventory, members))
        for task in selected:
            assignments[task].add(source)
    return assignments


def audit_content(tasks, inventory, families, content):
    readers = content_readers(inventory, families, content)
    for source in sorted(content | SHARED_INPUTS):
        reaching = readers.get(source, set())
        required = seed_readers(inventory, source)
        required |= {t for t in reaching if source in inventory[t]["content_direct"]}
        for field in ("keyed", "inputs"):
            receiving = {t for t in inventory if source in tasks[t][field] and source in tasks[t]["keyed"]}
            audit_readers(source, inventory, reaching, receiving, required, 1)
            if sum(t.startswith("agent-acceptance:") for t in reaching) > 10:
                for family in {inventory[t]["family"] for t in reaching}:
                    members = {t for t in reaching if inventory[t]["family"] == family}
                    if required & members and (receiving - required) & members:
                        raise ValueError(f"{source}: family {family}: redundant {field} representative")


def explicit_catalog_inputs(fixture_content):
    receipt_schema = {"scripts/migrations/**"}
    snapshot = fixture_content | receipt_schema | {"scripts/release_snapshot.py", "apps/agent/session_cap.py"}
    return {
        "test_fixture_pack": fixture_content,
        "test_content_release": fixture_content | receipt_schema,
        "test_session_versions": fixture_content | receipt_schema,
        "test_session_liveness": snapshot,
        "test_release_snapshot": snapshot,
        "test_release_pickup": snapshot,
        "test_region_lands": snapshot,
        "test_release_rollback": snapshot
        | {
            "scripts/content_agent_catalogs.py",
            "scripts/content_check.py",
            "scripts/content_quest_effects.py",
            "scripts/content_event_rows.py",
            "apps/agent/event_rows.py",
            "scripts/content_plan.py",
            "scripts/content_rollback.py",
            "scripts/seed_content.py",
            "scripts/world_content_references.py",
        },
        "test_release_snapshot_locks": snapshot,
        "test_release_snapshot_economy": snapshot,
        "test_content_plan": fixture_content
        | receipt_schema
        | {f"{SHIPPED}/media/images/locations/greyvale_south_road.png"},
        "test_rollback_media": snapshot
        | {
            "scripts/content_rollback.py",
            f"{SHIPPED}/media/images/locations/greyvale_south_road.png",
            f"{SHIPPED}/media/sounds/music/wonder.mp3",
        },
        "test_content_removal": snapshot,
        "test_content_removal_races": snapshot,
        "test_seed_reseed_rollback": receipt_schema,
    }


MIGRATE_IMAGE_FILES = {
    ".dockerignore",
    "deploy/compose.yml",
    "deploy/migrate.Dockerfile",
    "scripts/content-apply.sh",
    "scripts/publish-media.ts",
    "scripts/deploy_smoke_bucket.py",
    "scripts/migrate.ts",
    "scripts/seed_catalogs.ts",
    "scripts/seed_cache.ts",
    "scripts/pyproject.toml",
    "scripts/uv.lock",
}
MIGRATE_IMAGE_TREES = {
    "scripts/migrations/",
    "apps/server/src/",
    "packages/shared/",
    "schema/",
    "games/divineruin/content/",
    "games/divineruin/media/",
    "apps/mobile/assets/sounds/",
}
MIGRATE_IMAGE_MODULES = {"scripts", "apps/agent"}
MIGRATE_IMAGE_INPUTS = (
    MIGRATE_IMAGE_FILES
    | {directory + "**" for directory in MIGRATE_IMAGE_TREES}
    | {directory + "/*.py" for directory in MIGRATE_IMAGE_MODULES}
)


def include_migrate_image(task, unkeyed, shared_key):
    task["inputs"] += sorted(MIGRATE_IMAGE_INPUTS)
    # Restore keys only where Proof already omits these files from task keys.
    keyed = {
        path
        for path in unkeyed
        if path in MIGRATE_IMAGE_FILES
        or path.startswith(tuple(MIGRATE_IMAGE_TREES))
        or (path.endswith(".py") and Path(path).parent.as_posix() in MIGRATE_IMAGE_MODULES)
    } | {shared_key, media_asset_keys(SHIPPED), media_asset_keys(FIXTURE)}
    task["keyed"] += sorted(keyed)
