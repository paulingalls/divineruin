"""Resolve dynamically registered abilities into Proof inputs."""

import json
from functools import cache

from pack_selection import FIXTURE, SHIPPED, content_path
from proof_source_cache import source_text

ABILITY_REGISTRY = "apps/agent/ability_registry.py"
ABILITY_LOADER = "apps/agent/ability_registry_catalog.py"
ABILITY_MANIFEST = "ability_modules.json"
ABILITY_SCHEMA = "schema/ability_modules.schema.json"


@cache
def registration_roots(pack, manifest):
    mapping = json.loads(source_text(content_path(pack, manifest)))
    return frozenset(f"apps/agent/{module}.py" for module in mapping.values())


def add_ability_task_inputs(tasks, inventory):
    for name, meta in inventory.items():
        if ABILITY_REGISTRY not in meta["content_closure"]:
            continue
        pack = meta["pack"]
        keys = [
            content_path(pack, ABILITY_MANIFEST),
            ABILITY_REGISTRY,
            ABILITY_LOADER,
            *sorted(registration_roots(pack, ABILITY_MANIFEST)),
        ]
        tasks[name]["inputs"] += [*keys, ABILITY_SCHEMA]
        tasks[name]["keyed"] += keys


def ability_content_inputs(graph, seeded_data):
    inputs = {}
    for pack in (FIXTURE, SHIPPED):
        providers = registration_roots(pack, ABILITY_MANIFEST)
        closure = set().union(*(graph[provider]["closure"] for provider in providers))
        # The checker imports registration and profile code. Gameplay imports are lazy.
        inputs[pack] = sorted(providers | (closure & seeded_data) | {ABILITY_LOADER})
    return inputs
