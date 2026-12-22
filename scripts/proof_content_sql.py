"""Discover content filenames and seeded catalog queries in Python source."""

import ast
import json
import re
from functools import cache
from pathlib import Path

from pack_prompt_census import PROMPT_MODULES
from pack_selection import FIXTURE, SHIPPED, content_path
from proof_source_cache import source_ast, source_text

SOUND_ASSET_KEYS = f"{{{content_path(SHIPPED, 'audio_manifest.json')},apps/mobile/assets/sounds/**}}"

SQL_READ = re.compile(r"\b(?:FROM|JOIN)\s+([a-z_]+)", re.IGNORECASE)
_TABLES = {}


# DB readers are explicit: importing db alone does not establish a catalog read.
CONTENT_LOADERS = {
    "action_sounds": ("action_sound_content",),
    "combat_sounds": ("action_sound_content", "combat_sound_content"),
    "archetype_abilities": ("abilities",),
    "archetype_milestones": ("milestones",),
    "archetypes": ("archetypes", "_gods_content", "creation_subset"),
    "creation_offer": ("creation_subset",),
    "companions": ("companion_profiles", "voices"),
    "creatures": ("creature_catalog",),
    "cultures": ("world_cultures",),
    "regions": ("world_regions",),
    "encounter_templates": ("db_content_queries",),
    "errand_templates": ("db_content_queries",),
    "factions": ("db_content_queries",),
    "locations": ("db_content_queries",),
    "lore_entries": ("db_content_queries",),
    "scenes": ("db_content_queries",),
    "training_programs": ("db_content_queries",),
    "gathering_nodes": ("db_content_queries", "db_mutations_gathering"),
    "items": ("db_content_queries", "db_queries", "db_inventory_snapshot"),
    "materials_catalog": (
        "materials",
        "db_content_queries",
        "db_queries",
        "db_inventory_snapshot",
    ),
    "npcs": ("npcs", "db_content_queries", "db_queries", "voices"),
    "npc_state": ("db_queries",),
    "quests": ("db_content_queries", "db_queries"),
    "loot_tables": ("db_content_queries", "creature_loot_catalog"),
    "gods": ("_gods_content", "voices", "creation_subset"),
    "unbound": ("unbound_autonomy",),
    "ability_modules": ("ability_registry_catalog", "ability_registry"),
    "scene_encounters": (
        "scene_encounter_registry_catalog",
        "scene_encounter_registry",
    ),
    "encounter_families": ("encounter_registry_catalog", "encounter_registry"),
    "engine_implementations": ("_gods_content",),
    "mentor_variants": ("ability_variants",),
    "pricing": ("pricing_queries",),
    "quality_outcomes": ("quality_outcomes",),
    "hollowed_hallucinations": ("hollowed_hallucinations",),
    "racial_resonance_bonuses": ("racial_resonance", "creation_subset"),
    "recipes": ("recipes",),
    "role_archetypes": ("role_archetypes", "voices"),
    "settlement_templates": ("settlement_templates",),
    "spells": ("spells",),
    "training_activity_types": ("training_rules", "purification_tools"),
    "world_clock": ("aethos_clock",),
    "prompt_world": ("prompt_world",),
    "events": (),
    "inventory_pools": (),
    "level_progression": (),
    "voice_registry": ("voices",),
}
CONTENT_LOADERS = {
    f"{name}.json": {f"apps/agent/{module}.py" for module in modules} for name, modules in CONTENT_LOADERS.items()
}
CONTENT_LOADERS["audio_manifest.json"] = {"scripts/content_check.py"}


def seed_tables():
    """`scripts/seed_content.py` TABLE_MAP: content file name -> seeded table."""
    if not _TABLES:
        tree = source_ast("scripts/seed_content.py")
        tables = [
            ast.literal_eval(n.value)
            for n in tree.body
            if isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "TABLE_MAP" for t in n.targets)
        ]
        if len(tables) != 1 or not tables[0]:
            raise ValueError("scripts/seed_content.py: missing TABLE_MAP")
        _TABLES.update(tables[0])
    return _TABLES


@cache
def string_literals(path):
    docstrings, literals = set(), set()
    for node in ast.walk(source_ast(path)):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and (
            ast.get_docstring(node, clean=False) is not None
        ):
            docstrings.add(node.body[0].value)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and node not in docstrings:
            literals.add(node.value)
    return frozenset(literals)


def content_literals(path, content):
    literals = string_literals(path)
    return {source for source in content if source in literals or Path(source).name in literals}


def sql_reads(path, content, pack):
    """Exclude INSERT and DELETE statements that set up test-owned fixture rows."""
    files = {table: content_path(pack, name) for name, table in seed_tables().items()}
    return {
        files[table]
        for text in string_literals(path)
        if not text.lstrip().upper().startswith(("INSERT", "DELETE"))
        for table in SQL_READ.findall(text)
        if table in files and files[table] in content
    }


def content_check_task(checker, pack, registration_inputs):
    # The lexical closure follows gameplay-only imports. The seed provider
    # audits the imports actually loaded by the validator against seeded-data.
    audit = set(json.loads(source_text("proof.yaml"))["inputs"]["seeded-data"])
    if missing := set(checker["direct"]) - audit:
        raise ValueError(f"content checker imports missing from seeded-data: {sorted(missing)}")
    sources = sorted(audit.intersection(checker["closure"]) | set(registration_inputs))
    run = f"GAME_PACK_DIR={pack} uv run --frozen --project scripts python scripts/content_check.py"
    identity_inputs = []
    if pack == FIXTURE:
        identity_check = "scripts/fixture_world_ids.py"
        identity_inputs = [identity_check, content_path(SHIPPED, "*.json")]
        run += f" && uv run --frozen --project scripts python {identity_check} {FIXTURE} {SHIPPED}"
    return {
        "run": run,
        "sets": ["commit", "land", "super"],
        "links": ["scripts/.venv"],
        "inputs": [
            content_path(pack, "**"),
            "$content-check",
            *sources,
            *identity_inputs,
        ],
        "keyed": [
            content_path(pack, "*.json"),
            "schema/vocabulary.schema.json",
            "schema/wire/events/world.schema.json",
            "apps/mobile/assets/sounds/**" if pack == FIXTURE else SOUND_ASSET_KEYS,
            *sources,
            *identity_inputs,
        ],
    }


def content_validation_tasks(checker, registration_inputs):
    prompt_inputs = [
        "scripts/pack_prompt_census.py",
        "scripts/game_pack.py",
        *(f"apps/agent/{module}.py" for module in PROMPT_MODULES),
        content_path(SHIPPED, "*.json"),
    ]
    return {
        "content-check": content_check_task(checker, SHIPPED, registration_inputs[SHIPPED]),
        "content-check-fixture": content_check_task(checker, FIXTURE, registration_inputs[FIXTURE]),
        "pack-prompt-census": {
            "run": f"GAME_PACK_DIR={SHIPPED} python3 scripts/pack_prompt_census.py --expect 0",
            "sets": ["commit", "land", "super"],
            "inputs": prompt_inputs,
            "keyed": prompt_inputs,
        },
    }
