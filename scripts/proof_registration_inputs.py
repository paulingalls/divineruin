"""Resolve dynamically registered pack providers into Proof inputs."""

import json
from functools import cache

from pack_selection import FIXTURE, SHIPPED, content_path
from proof_source_cache import source_text

ABILITY_REGISTRY = "apps/agent/ability_registry.py"
ABILITY_LOADER = "apps/agent/ability_registry_catalog.py"
ABILITY_MANIFEST = "ability_modules.json"
ABILITY_SCHEMA = "schema/ability_modules.schema.json"
ENCOUNTER_REGISTRY = "apps/agent/encounter_registry.py"
ENCOUNTER_CONTENT = "apps/agent/encounter_family_content.py"
ENCOUNTER_MANIFEST = "encounter_families.json"
SCENE_REGISTRY = "apps/agent/scene_encounter_registry.py"
SCENE_MANIFEST = "scene_encounters.json"
SCENE_LOADER = "apps/agent/scene_encounter_registry_catalog.py"
REGISTRATION_MANIFESTS = {
    ABILITY_REGISTRY: ABILITY_MANIFEST,
    ENCOUNTER_REGISTRY: ENCOUNTER_MANIFEST,
    ENCOUNTER_CONTENT: ENCOUNTER_MANIFEST,
    SCENE_REGISTRY: SCENE_MANIFEST,
}


@cache
def registration_roots(pack, manifest):
    mapping = json.loads(source_text(content_path(pack, manifest)))
    return frozenset(f"apps/agent/{module}.py" for module in mapping.values())


def _add_registry_inputs(tasks, inventory, registry, manifest, loader, schemas):
    for name, meta in inventory.items():
        if registry not in meta["content_closure"]:
            continue
        pack = meta["pack"]
        keys = [
            content_path(pack, manifest),
            registry,
            loader,
            *sorted(registration_roots(pack, manifest)),
        ]
        tasks[name]["inputs"] += [*keys, *schemas]
        tasks[name]["keyed"] += keys


def add_registration_task_inputs(tasks, inventory):
    _add_registry_inputs(
        tasks,
        inventory,
        ENCOUNTER_REGISTRY,
        ENCOUNTER_MANIFEST,
        "apps/agent/encounter_registry_catalog.py",
        ("schema/encounter_families.schema.json", "schema/creatures.schema.json"),
    )
    _add_registry_inputs(
        tasks,
        inventory,
        ABILITY_REGISTRY,
        ABILITY_MANIFEST,
        ABILITY_LOADER,
        (ABILITY_SCHEMA,),
    )
    _add_registry_inputs(
        tasks,
        inventory,
        SCENE_REGISTRY,
        SCENE_MANIFEST,
        SCENE_LOADER,
        ("schema/scene_encounters.schema.json", ABILITY_SCHEMA),
    )


def registration_content_inputs(graph, seeded_data):
    inputs = {}
    for pack in (FIXTURE, SHIPPED):
        providers = (
            registration_roots(pack, ABILITY_MANIFEST)
            | registration_roots(pack, SCENE_MANIFEST)
            | registration_roots(pack, ENCOUNTER_MANIFEST)
        )
        closure = set().union(*(graph[provider]["closure"] for provider in providers))
        # The checker imports registration and profile code. Gameplay imports are lazy.
        inputs[pack] = sorted(providers | (closure & seeded_data) | {ABILITY_LOADER, SCENE_LOADER})
    return inputs
