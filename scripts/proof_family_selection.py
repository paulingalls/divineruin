"""Resolve runtime Python roots and assign family-owned acceptance keys."""

import ast
import json
import re
from functools import cache
from pathlib import Path

from pack_selection import ACCEPTANCE, FIXTURE, SHIPPED, content_path, split_proof_family, test_files
from proof_content_sql import content_literals, sql_reads
from proof_coverage_map import (
    first_reader,
    measurement_digests,
    ordinary_agent_source,
    ordinary_candidates,
)
from proof_registration_inputs import REGISTRATION_MANIFESTS, registration_roots
from proof_source_cache import source_ast, source_text

SHARED_CONTENT = {content_path(pack, "players.json") for pack in (FIXTURE, SHIPPED)}

E2E_FAMILIES = {"mobile-e2e", "web-e2e"}

CHARACTER_SEED = "e2e/fixtures/seed-character.py"
E2E_PYTHON = {
    "e2e:chromium": (
        "e2e/fixtures/inventory-snapshot.py",
        "e2e/fixtures/crafted-sale.py",
        CHARACTER_SEED,
    ),
    "e2e:home-character": (CHARACTER_SEED,),
}
E2E_CONTENT = {
    "e2e:home-character": ("companions.json", "prompt_world.json"),
}

ROOTS = ("apps/agent", "apps/agent/tests", "scripts")
SYNTHETIC = (
    "creation_tools",
    "db_mutations_companion",
    "companion_relationship_queries",
    "combat_agent",
)
PATH_LOADED = {
    "apps/agent/tests/pack_files.py": [
        "scripts/game_pack.py",
        "scripts/pack_selection.py",
    ],
}
ABSENT_IMPORTS = {"apps/agent/tests/acceptance/test_exploration_collapse.py"}  # Asserts ModuleNotFoundError.


CONTENT_FIXTURES = {
    "conftest.py",
    "_postgres_fixtures.py",
    "_db_lifecycle.py",
    "_livekit.py",
}


def behavioral_closure(entry, graph, roots):
    pending, found = [entry], set()
    while pending:
        path = pending.pop()
        if path in found or Path(path).name in CONTENT_FIXTURES:
            continue
        if path not in graph:
            raise ValueError(f"{entry}: missing behavioral Python root {path}")
        found.add(path)
        pending.extend(set(graph[path]["direct"]) - found)
        pending.extend(roots(path) - found)
    return frozenset(found)


def load_families(content):
    known_reads = content
    path = "scripts/proof-families.json"
    rows = json.loads(source_text(path))
    if not isinstance(rows, list) or not rows:
        raise ValueError(f"{path}: expected nonempty family list")
    families = {}
    for row in rows:
        if not isinstance(row, dict) or "name" not in row:
            raise ValueError(f"{path}: invalid family schema: {row!r}")
        name = row["name"]
        if not isinstance(name, str) or not name.strip() or name in families:
            raise ValueError(f"{path}: empty or duplicate family name: {name!r}")
        pattern_fields = ("tests", "owns") if name in E2E_FAMILIES else ("owns",)
        if set(row) != {"name", "reads", *pattern_fields}:
            raise ValueError(f"{path}: invalid family schema for {name}: {row!r}")
        patterns = {}
        for field in pattern_fields:
            values = row[field]
            if not isinstance(values, list) or (field == "tests" and not values):
                raise ValueError(f"family {name}: {field} must be a {'nonempty ' if field == 'tests' else ''}list")
            try:
                if any(not isinstance(v, str) or not v for v in values):
                    raise ValueError(f"family {name}: invalid {field} pattern")
                patterns[field] = [re.compile(v) for v in values]
            except re.error as error:
                raise ValueError(f"family {name}: invalid {field} regex: {error}") from error
        reads = row["reads"]
        if not isinstance(reads, list) or any(not isinstance(v, str) or v not in known_reads for v in reads):
            raise ValueError(f"family {name}: reads must name existing content JSON paths: {reads!r}")
        if len(set(reads)) != len(reads) or content_path(SHIPPED, "players.json") in reads:
            raise ValueError(f"family {name}: duplicate or shared reads: {reads!r}")
        families[name] = {**patterns, "reads": set(reads)}
    owned = {Path(p).name for p in set().union(*(family["reads"] for family in families.values()), SHARED_CONTENT)}
    if missing := {Path(p).name for p in content} - owned:
        raise ValueError(f"content has no reader family: {sorted(missing)}")
    return families


def matches(patterns, path):
    return any(pattern.fullmatch(path) for pattern in patterns)


def acceptance_family(path, families):
    name, _ = split_proof_family(path)
    if name not in families or name in E2E_FAMILIES:
        raise ValueError(f"{path}: unknown acceptance family {name!r}")
    return name


def e2e_family(path, families):
    owners = [name for name, family in families.items() if matches(family.get("tests", ()), path)]
    if len(owners) != 1:
        raise ValueError(f"{path}: expected one family; matching families={owners}")
    return owners[0]


def path_loaded(tree):
    return any(
        isinstance(n, ast.Call)
        and isinstance(n.func, ast.Attribute)
        and n.func.attr in {"spec_from_file_location", "run_path"}
        for n in ast.walk(tree)
    )


def explicit_roots(path, graph):
    if manifest := REGISTRATION_MANIFESTS.get(path):
        return registration_roots(FIXTURE, manifest) | registration_roots(SHIPPED, manifest)
    local = set()
    tree = source_ast(path)
    if graph[path].get("localReason") and path not in ABSENT_IMPORTS:
        if path == "apps/agent/tests/agent_tool_profiles.py":
            roots = {str(p) for p in Path("apps/agent").glob("*_agent.py")}
        else:
            literals = {
                node.value
                for node in ast.walk(tree)
                if isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and re.fullmatch(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*", node.value)
            }
            roots = {
                str(Path(root) / (literal.replace(".", "/") + ".py")) for root in ROOTS for literal in literals
            } & graph.keys()
        if not roots:
            raise ValueError(f"{path}: unrooted dynamic import: {graph[path]['localReason']}")
        local.update(roots)
    if path_loaded(tree):
        if path not in PATH_LOADED:
            raise ValueError(f"{path}: undeclared path-loaded Python root")
        local.update(PATH_LOADED[path])
    return frozenset(local)


def runtime_closure(entry, graph, roots):
    pending = [entry]
    closure = set()
    while pending:
        path = pending.pop()
        if path in closure:
            continue
        if path not in graph:
            raise ValueError(f"{entry}: missing Python root {path}")
        closure.add(path)
        pending.extend(set(graph[path]["closure"]) - closure)
        pending.extend(roots(path) - closure)
    return frozenset(closure)


def task_inventory(acceptance, e2e, graph, families, packs):
    inventory = {}
    behavioral = {}
    content = content_inventory()
    acceptance_families = {str(path): acceptance_family(path, families) for path in test_files(ACCEPTANCE)}

    @cache
    def load_roots(path):
        return explicit_roots(path, graph)

    @cache
    def closure(path):
        return runtime_closure(path, graph, load_roots)

    @cache
    def read_sql(path, pack):
        return sql_reads(path, content, pack)

    @cache
    def literals(path, pack):
        return content_literals(path, {p for p in content if p.startswith(f"{pack}/")})

    for task, paths in {**{t: [p] for t, p in acceptance.items()}, **e2e}.items():
        pack = packs.get(task, SHIPPED)
        memberships = (
            {acceptance_families[acceptance[task]]}
            if task in acceptance
            else {e2e_family(path, families) for path in paths}
        )
        if len(memberships) != 1:
            raise ValueError(f"task {task}: empty or conflicting families {sorted(memberships)}")
        entry = acceptance.get(task)
        if entry:
            preferred = set(closure(entry))
            roots = [
                "apps/agent/tests/conftest.py",
                *[f"apps/agent/{m}.py" for m in SYNTHETIC],
            ]
            roots += [str(p / "conftest.py") for p in Path(entry).parents if (p / "conftest.py").is_file()]
            full = preferred | set().union(*(closure(p) for p in roots))
        elif python_roots := E2E_PYTHON.get(task):
            entry = python_roots[0] if task == "e2e:chromium" else paths[0]
            preferred = full = set().union(*(closure(path) for path in python_roots))
        else:
            entry = paths[0]
            preferred = full = set()
        entries = set(E2E_PYTHON.get(task, (entry,))) & graph.keys()
        for root in entries:
            if root not in behavioral:
                behavioral[root] = behavioral_closure(root, graph, load_roots)
        modules = set().union(*(behavioral[root] for root in entries))
        helpers = {p for p in modules - entries if p.startswith("apps/agent/tests/")}
        direct_content = set().union(*(literals(root, pack) | read_sql(root, pack) for root in entries))
        direct_content.update(content_path(pack, filename) for filename in E2E_CONTENT.get(task, ()))
        named_roots = E2E_PYTHON.get(task, ())
        if task == "e2e:chromium":
            named_roots = (
                *named_roots,
                *paths,
                *map(str, sorted(Path("e2e/fixtures").glob("*.ts"))),
            )
        inventory[task] = {
            "pack": pack,
            "content_closure": modules,
            "content_direct": direct_content,
            "content_helper_reads": set().union(*(literals(p, pack) | read_sql(p, pack) for p in helpers)),
            "content_literals": set().union(*(literals(p, pack) for p in modules)),
            "path": entry,
            "named_roots": named_roots,
            "family": memberships.pop(),
            "preferred": preferred,
            "direct": set().union(*((set(graph[root]["direct"]) - {root}) | load_roots(root) for root in entries)),
            "closure": full,
        }
    if not inventory or not acceptance or any(not inventory[t]["closure"] for t in acceptance):
        raise ValueError("empty acceptance task/closure inventory")
    for name in families:
        if not any(m["family"] == name for m in inventory.values()):
            raise ValueError(f"empty family {name}: no tasks")
    for task, digest in measurement_digests(inventory).items():
        inventory[task]["measurement_digest"] = digest
    return inventory


NON_PYTHON = {
    "scripts/worktree-common.sh",
    "scripts/worktree-docker.sh",
    "scripts/ensure-db.ts",
}


def harness_source(source):
    return source.startswith("apps/agent/tests/") or source in NON_PYTHON


def select_readers(inventory, source, readers, budget):
    if sum(task.startswith("agent-acceptance:") for task in readers) <= 10:
        return set(readers)
    selected = set()
    for family in {inventory[t]["family"] for t in readers}:
        reaching = {t for t in readers if inventory[t]["family"] == family}
        preferred = {t for t in reaching if source in inventory[t]["preferred"]}
        candidates = sorted(
            preferred or reaching,
            key=lambda t: (len(inventory[t]["closure"]), inventory[t]["path"], t),
        )
        selected.update(candidates[:budget])
    return selected


def source_readers(inventory, families, source):
    readers = {t for t, m in inventory.items() if source in m["closure"]}
    owners = {name for name, family in families.items() if matches(family["owns"], source)}
    own = {t for t, m in inventory.items() if m["path"] == source}
    return readers, owners, own


def select_sources(inventory, families, sources, coverage):
    assignments = {task: set() for task in inventory}
    for source in sorted(sources):
        readers, owners, selected = source_readers(inventory, families, source)
        if harness_source(source):
            selected |= select_readers(inventory, source, readers, 1)
            selected.update(t for t, m in inventory.items() if m["family"] in owners)
        else:
            direct = {t for t, m in inventory.items() if source in m["direct"]}
            if sum(t.startswith("agent-acceptance:") for t in direct) <= 10:
                selected |= direct
            shared = sum(t.startswith("agent-acceptance:") for t in readers) > 10
            for family in owners | {inventory[t]["family"] for t in readers}:
                members = {t for t, m in inventory.items() if m["family"] == family}
                reaching = readers & members
                if not shared and (family not in owners or reaching):
                    selected |= reaching
                elif shared and reaching and ordinary_agent_source(source):
                    selected |= coverage.select(source, inventory, reaching, selected & members)
                elif not selected & members:
                    candidates = ordinary_candidates(inventory, source, reaching) or members
                    selected.add(first_reader(inventory, candidates))
        for task in selected:
            assignments[task].add(source)
    return assignments


def audit_readers(source, inventory, readers, receiving, required, budget):
    shared = sum(t.startswith("agent-acceptance:") for t in readers) > 10
    expected = required | (set() if shared else readers)
    if missing := expected - receiving:
        raise ValueError(f"orphan {source}: missing direct coverage/input: {sorted(missing)}")
    if extra := receiving - readers - required:
        raise ValueError(f"{source}: unexpected receivers: {sorted(extra)}")
    if shared:
        for family in {inventory[t]["family"] for t in readers}:
            reaching = {t for t in readers if inventory[t]["family"] == family}
            selected = {t for t in receiving - required if inventory[t]["family"] == family}
            if not receiving & reaching:
                raise ValueError(f"orphan {source}: family {family}: missing representative coverage/input")
            if len(selected) > budget:
                raise ValueError(f"{source}: family {family}: representative cap exceeded {sorted(selected)}")


def audit_selection(tasks, inventory, families, sources, coverage):
    for source in sorted(sources):
        readers, owners, own = source_readers(inventory, families, source)
        receiving = {t for t in inventory if source in tasks[t]["keyed"] and source in tasks[t]["inputs"]}
        if harness_source(source):
            required = own | {t for t, m in inventory.items() if m["family"] in owners}
            audit_readers(source, inventory, readers, receiving, required, 1)
            continue
        direct = {t for t, m in inventory.items() if source in m["direct"]}
        required = own | (direct if sum(t.startswith("agent-acceptance:") for t in direct) <= 10 else set())
        if missing := required - receiving:
            raise ValueError(f"orphan {source}: missing direct coverage/input: {sorted(missing)}")
        shared = sum(t.startswith("agent-acceptance:") for t in readers) > 10
        for family in families:
            members = {t for t, m in inventory.items() if m["family"] == family}
            reaching = readers & members
            selected = receiving & members
            if not shared and (family not in owners or reaching):
                if selected != (reaching | (required & members)):
                    raise ValueError(f"{source}: family {family}: reader coverage/input mismatch")
                continue
            if family not in owners and not reaching:
                if selected:
                    raise ValueError(f"{source}: family {family}: unexpected receivers {sorted(selected)}")
                continue
            if not selected:
                raise ValueError(f"orphan {source}: family {family}: missing representative coverage/input")
            if reaching and (extra := selected - reaching):
                raise ValueError(f"{source}: family {family}: representatives do not reach source: {sorted(extra)}")
            if shared and reaching and ordinary_agent_source(source):
                coverage.audit(source, family, inventory, reaching, selected, required & members)
            elif len(selected - required) > (0 if required & members else 1):
                raise ValueError(f"{source}: family {family}: representative cap exceeded {sorted(selected)}")


def content_inventory():
    paths = {p.as_posix() for pack in (FIXTURE, SHIPPED) for p in Path(pack, "content").glob("*.json") if p.is_file()}
    if not paths or not paths >= SHARED_CONTENT:
        raise ValueError("missing pack inventory or players.json")
    return paths
