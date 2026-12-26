"""Generate per-file deterministic acceptance tasks and shared-file representatives."""

import ast
import json
import os
import shlex
import subprocess
from pathlib import Path

from pack_selection import (
    ACCEPTANCE,
    FIXTURE,
    PAID_MARKS,
    SHIPPED,
    content_path,
    file_marks,
    file_pack,
    test_files,
)
from proof_catalog_selection import (
    SHARED_INPUTS,
    audit_content,
    explicit_catalog_inputs,
    include_migrate_image,
    select_content,
)
from proof_content_sql import MEDIA_ASSET_GLOBS, content_validation_tasks
from proof_coverage_map import COLLECTOR, OUTPUT_ENV, load_map
from proof_e2e_tasks import e2e_tasks
from proof_family_selection import (
    E2E_PYTHON,
    SYNTHETIC,
    audit_selection,
    content_inventory,
    explicit_roots,
    load_families,
    runtime_closure,
    select_sources,
    task_inventory,
)
from proof_named_file_readers import (
    NON_PYTHON,
    add_provider_readers,
    audit_named,
    audit_nonempty,
    data_inventory,
    named_readers,
    select_named,
)
from proof_python_units import standalone_import_task, unit_tasks
from proof_registration_inputs import (
    add_registration_task_inputs,
    registration_content_inputs,
)
from proof_runtime_inputs import (
    CONFIG,
    LAUNCHES,
    agent_environment,
    assign_runtime,
    calls,
)
from proof_schema_selection import assign_schemas, audit_schemas
from proof_source_cache import source_ast, source_text

ROOTS = ["apps/agent", "apps/agent/tests", "scripts"]
CONFTESTS = ["apps/agent/tests/conftest.py", str(ACCEPTANCE / "conftest.py")]
RUNTIME_DOCUMENTS = {
    "agent-acceptance:test_play_queries": ["scripts/play_queries/*.sql", "docs/milestones/17_live_world.md"],
    "agent-acceptance:test_ops_async_reset_runbook": ["docs/ops/async-activity-reset.md"],
    "agent-acceptance:test_ops_world_tick_runbook": ["docs/ops/world-tick.md"],
}
# Registered-tool tests reach their feature modules through packet dispatch.
REGISTERED_TOOL_READERS = {
    "agent-acceptance:test_retreat": "apps/agent/combat_retreat.py",
}
SHARED_KEY = "packages/shared/**/*.{ts,tsx,json}"
PROVIDER_DRIVER = {"scripts/proof_acceptance_stack.py", "scripts/pack_selection.py"}
BUN_TEST_INPUTS = [
    "proof.yaml",
    "scripts/bun-test-targets.ts",
    "scripts/bun-pack-selection.ts",
    "scripts/bun-pack-preload.ts",
    "scripts/bun-pack-test.ts",
    "scripts/proof-db-clone.ts",
    "scripts/game-pack.cjs",
    "packages/shared/fixtures/pack-file.ts",
    "{apps/{mobile,server,web},packages/{design-tokens,shared}}/bunfig.toml",
]
MARKERS = " and ".join(["acceptance", *(f"not {mark}" for mark in sorted(PAID_MARKS))])


def imports(path):
    return {"imports-of": path, "python-path": ROOTS}


def partitions(path):
    tree = source_ast(path)
    if Path(path).stem == "test_choir_capstone":
        names = []
        for node in tree.body:
            if isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
                raise ValueError(f"{path}: unsupported collected class")
            if isinstance(node, (ast.Import, ast.ImportFrom)) and any(
                (a.asname or a.name).startswith(("test_", "Test")) for a in node.names
            ):
                raise ValueError(f"{path}: unsupported imported test")
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_"):
                names.append(node.name)
            elif isinstance(node, (ast.Assign, ast.AnnAssign)):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                if any(isinstance(t, ast.Name) and t.id.startswith("test_") for t in targets):
                    raise ValueError(f"{path}: unsupported collected assignment")
        if not names:
            raise ValueError(f"{path}: no tests")
        return [(name, "::" + name, "") for name in names]
    if Path(path).stem == "test_companion_reinvitation":
        # Each journey is minutes of real-time speech, so they run side by side.
        tests = [n for n in tree.body if isinstance(n, ast.AsyncFunctionDef) and n.name.startswith("test_")]
        if len(tests) != 1 or len(tests[0].decorator_list) != 1:
            raise ValueError(f"{path}: expected one parametrized journey")
        rows = ast.literal_eval(tests[0].decorator_list[0].args[1])
        return [(row[0], f"::{tests[0].name}[{'-'.join(row)}]", "") for row in rows]
    if Path(path).stem == "test_terrain_commands":
        values = [
            ast.literal_eval(n.value)
            for n in tree.body
            if isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "TERRAINS" for t in n.targets)
        ]
        if len(values) != 1 or len(values[0]) < 6:
            raise ValueError(f"{path}: expected TERRAINS partition")
        names = [row[0] for row in values[0]]
        if any(not isinstance(n, str) or not n.isidentifier() for n in names) or len(set(names)) != len(names):
            raise ValueError(f"{path}: unsupported terrain names")
        a, b = " or ".join(names[:5]), " or ".join(names[5:])
        return [
            ("a", "", f" -k {shlex.quote('(' + a + ')')}"),
            ("b", "", f" -k {shlex.quote('(' + b + ') and not (' + a + ')')}"),
            ("other", "", f" -k {shlex.quote('not (' + a + ' or ' + b + ')')}"),
        ]
    return [("", "", "")]


def tracked(*roots: str, suffix: str) -> list[str]:
    """Source files under roots, skipping hidden directories.

    Proof runs this in a sandbox that is not a git checkout, so `git ls-files` is unavailable.
    Every local virtualenv (.venv, scripts/audio/.venv-sa3) is hidden, and no tracked Python
    file sits under a hidden directory; a venv's files must never become declaration inputs.
    """
    return sorted(
        str(p)
        for root in roots
        for p in Path(root).rglob(f"*{suffix}")
        if not any(part.startswith(".") for part in p.relative_to(root).parts)
    )


def acceptance_name(path, suffix):
    return f"agent-acceptance:{Path(path).stem}" + (f":{suffix}" if suffix else "")


def acceptance_partitions():
    tests = test_files(ACCEPTANCE)
    paid = {str(p) for p in tests if file_marks(p) & PAID_MARKS}
    entries = [str(p) for p in tests if str(p) not in paid]
    if len({Path(p).stem for p in entries}) != len(entries):
        raise ValueError("duplicate acceptance stems")
    return {path: partitions(path) for path in entries}


def python_graph():
    paths = tracked("apps/agent", "scripts", suffix=".py")
    python_helpers = {path for helpers in E2E_PYTHON.values() for path in helpers}
    paths.extend(sorted(python_helpers))
    launches = sorted({root for roots in LAUNCHES.values() for root in roots})
    result = subprocess.run(
        ["bun", "scripts/proof-python-closure.ts"],
        input=json.dumps(
            {
                "paths": paths,
                "launches": [root for root in launches if not root.endswith(".py")],
            }
        ),
        text=True,
        capture_output=True,
        check=True,
    )
    resolved = json.loads(result.stdout)
    for root in launches:
        if root.endswith(".py"):
            resolved["runtime"][root] = resolved["graph"][root]["closure"]
    return paths, python_helpers, resolved


def main():
    bun_tasks = json.loads(source_text("scripts/proof-bun-tasks.json"))
    subprocess.run(
        ["bun", "scripts/proof-bun-ownership.ts"],
        input=json.dumps(
            {
                name: {
                    "needs": task.get("needs", []),
                    "args": shlex.split(task["run"]),
                    "owned": [
                        entry["imports-of"]
                        for entry in task["inputs"]
                        if isinstance(entry, dict) and "imports-of" in entry
                    ],
                }
                for name, task in bun_tasks.items()
            }
        ),
        text=True,
        check=True,
    )
    paths, python_helpers, resolved = python_graph()
    graph = resolved["graph"]
    sources = set(paths) - python_helpers
    data = data_inventory()
    restored = sources | data | NON_PYTHON
    shared_key = sorted(
        p for suffix in (".ts", ".tsx", ".json") for p in tracked("packages/shared", suffix=suffix) if p not in data
    )
    tasks = e2e_tasks()
    tasks["e2e:home-character"]["keyed"] += shared_key
    e2e = {
        name: [
            item["imports-of"]
            for item in task["inputs"]
            if isinstance(item, dict) and item["imports-of"].startswith("e2e/specs/")
        ]
        for name, task in tasks.items()
    }
    content = content_inventory()
    acceptance = {}
    packs = {}
    for path, parts in acceptance_partitions().items():
        pack = file_pack(Path(path))
        conftests = [
            str(p / "conftest.py")
            for p in Path(path).parents
            if str(p).startswith(str(ACCEPTANCE)) and (p / "conftest.py").exists()
        ]
        inputs = [
            imports(path),
            *[imports(f"apps/agent/{module}.py") for module in SYNTHETIC],
            "packages/shared/fixtures/**",
            imports(CONFTESTS[0]),
            *[imports(p) for p in conftests],
            "$stack",
            "apps/agent/pyproject.toml",
            "apps/agent/uv.lock",
            "apps/agent/.python-version",
            "apps/agent/tests/acceptance/**/*.feature",
            "apps/agent/tests/fixtures/**",
            "apps/agent/tests/acceptance/fixtures/**",
            content_path(pack, "**"),
        ]
        configuration = any(calls(p) for p in graph[path]["closure"])
        if configuration:
            inputs += CONFIG
        if Path(path).name in {
            "test_live_material_inventory.py",
            "test_m17_spell_sfx_capstone.py",
        }:
            inputs += [{"imports-of": root} for root in LAUNCHES[path]]
        if "apps/agent/tests/agent_tool_profiles.py" in graph[path]["closure"]:
            inputs += [imports(str(p)) for p in sorted(Path("apps/agent").glob("*_agent.py"))]
        task = {
            "env": [OUTPUT_ENV],
            "sets": ["sprint", "agent-acceptance"],
            "needs": ["acceptance-stack"],
            "links": ["node_modules", "apps/agent/.venv"],
            "inputs": inputs,
            "keyed": [p for p in CONFIG if p.startswith("packages/shared/")] if configuration else [],
        }
        for suffix, selector, expression in parts:
            name = acceptance_name(path, suffix)
            target = path.removeprefix("apps/agent/") + selector
            run = (
                f"ALLOW_PAID_TESTS= REQUIRE_REAL_LLM= GAME_PACK_DIR={pack} uv run --frozen --directory apps/agent "
                f"python ../../{COLLECTOR} {shlex.quote(name)} {shlex.quote(target)} -q -m '{MARKERS}'{expression}"
            )
            tasks[name] = {
                **task,
                "run": agent_environment(run),
                "inputs": [*inputs, COLLECTOR],
                "keyed": [*task["keyed"], COLLECTOR],
            }
            acceptance[name] = path
            packs[name] = pack
    for (
        name,
        task,
    ) in bun_tasks.items():  # Retain full Bun keys under the root unkeyed policy.
        media_keys = (
            [*MEDIA_ASSET_GLOBS, f"{SHIPPED}/media/**"]
            if any(isinstance(entry, str) and entry.startswith("$mobile-wire") for entry in task["inputs"])
            else []
        )
        tasks[name] = {
            **task,
            "keyed": [
                *sorted(restored),
                SHARED_KEY,
                *media_keys,
                *task.get("keyed", []),
            ],
        }
        if "scripts/bun-pack-test.ts" in task["run"]:
            tasks[name]["inputs"] = [*task["inputs"], *BUN_TEST_INPUTS]
        if "apps/agent/.venv" in task.get("links", []):
            prefix, separator, run = task["run"].partition(" && ")
            if prefix != "uv sync --project apps/agent --frozen" or not separator:
                raise ValueError(f"{name}: expected agent environment setup")
            tasks[name]["run"] = agent_environment(run)
    python_units = unit_tasks(restored, SHARED_KEY, content)
    tasks.update(python_units)
    if unknown := RUNTIME_DOCUMENTS.keys() - tasks.keys():
        raise SystemExit(f"runtime documents name no generated task: {sorted(unknown)}")
    for name, task in tasks.items():
        if "super" not in task["sets"]:
            task["sets"].append("super")
        if name not in acceptance and name not in e2e:
            task["inputs"] = ["$unit-stack" if item == "$stack" else item for item in task["inputs"]]
        expanded = []
        for item in task["inputs"]:
            path = item.get("imports-of") if isinstance(item, dict) else None
            if name in bun_tasks and isinstance(item, dict) and "python-path" in item:
                expanded += sorted(runtime_closure(path, graph, lambda source: explicit_roots(source, graph)))
            elif path in graph and graph[path].get("reason"):
                # Preserve conservative delivery; family assignments below control source keys.
                expanded += [*graph[path]["closure"], "apps/agent/**/*.py"]
            else:
                expanded.append(item)
        task["inputs"] = [
            *expanded,
            "$documentation-exclusions",
            *RUNTIME_DOCUMENTS.get(name, []),
        ]
    families = load_families(content)
    inventory = task_inventory(acceptance, e2e, graph, families, packs)
    for task, source in REGISTERED_TOOL_READERS.items():
        reader = inventory[task]
        if source not in reader["closure"]:
            raise ValueError(f"{task}: registered tool cannot reach {source}")
        reader["direct"].add(source)
    add_provider_readers(inventory)
    for meta in inventory.values():
        meta["closure"].add("scripts/worktree-docker.sh")
    ordinary_sources = (sources | NON_PYTHON) - SHARED_INPUTS - PROVIDER_DRIVER - {COLLECTOR}
    coverage = load_map()
    coverage.validate(acceptance.keys(), sources)
    assignments = select_sources(inventory, families, ordinary_sources, coverage)
    readers = named_readers(inventory, data)
    for name, selected in select_named(inventory, readers).items():
        assignments[name].update(selected)
    for selected in assignments.values():
        selected.update(PROVIDER_DRIVER)
    for name, selected in assignments.items():
        tasks[name]["keyed"] = [*tasks[name]["keyed"], *sorted(selected)]
        tasks[name]["inputs"] = [
            *tasks[name]["inputs"],
            *sorted(selected | inventory[name]["closure"]),
        ]
    audit_selection(tasks, inventory, families, ordinary_sources, coverage)
    audit_named(tasks, inventory, readers)
    content_assignments = select_content(inventory, families, content)
    for name, selected in content_assignments.items():
        tasks[name]["keyed"] += sorted(selected)
        tasks[name]["inputs"] += sorted(selected)
    audit_content(tasks, inventory, families, content)
    add_registration_task_inputs(tasks, inventory)
    fixture_content = {path for path in content if path.startswith(f"{FIXTURE}/")}
    for name, paths in explicit_catalog_inputs(fixture_content).items():
        task = tasks[f"agent-acceptance:{name}"]
        task["inputs"] += sorted(paths)
        task["keyed"] += sorted(paths)
    for name in tasks.keys() - inventory.keys():
        selected_content = content if name in bun_tasks else content - fixture_content
        if name in python_units:
            selected_content = set()
        tasks[name]["keyed"] += sorted(selected_content | SHARED_INPUTS)
    runtime_sources = assign_runtime(tasks, inventory, resolved["runtime"])
    runtime_schemas = {path for path in runtime_sources if path.startswith("schema/")}
    for name in inventory:
        for field in ("inputs", "keyed"):
            tasks[name][field] = [
                entry for entry in tasks[name][field] if not isinstance(entry, str) or entry not in runtime_schemas
            ]
    runtime_keys = runtime_sources - set(shared_key) - content - SHARED_INPUTS - restored
    runtime_keys = {path for path in runtime_keys if not path.startswith((f"{SHIPPED}/media/", f"{FIXTURE}/media/"))}
    for name in tasks.keys() - acceptance.keys():
        tasks[name]["keyed"] += sorted(runtime_keys - (runtime_schemas if name in e2e else set()))

    def frontend_sources(root):
        return {
            path
            for suffix in (".ts", ".tsx")
            for path in tracked(root, suffix=suffix)
            if ".test." not in path and "/__tests__/" not in path
        }

    server_sources = frontend_sources("apps/server/src")
    mobile_sources = frontend_sources("apps/mobile/src")
    web_sources = frontend_sources("apps/web/src")
    e2e_sources = {
        name: set(specs) | server_sources | (web_sources if name.startswith("e2e:web") else mobile_sources)
        for name, specs in e2e.items()
    }
    assign_schemas(tasks, inventory, content_assignments, e2e_sources, runtime_schemas)
    audit_nonempty(
        tasks,
        {p for p in sources if p.startswith("apps/agent/tests/")} | NON_PYTHON | data,
        json.loads(source_text("proof.yaml"))["inputs"],
        graph,
    )
    seeded_data = set(json.loads(source_text("proof.yaml"))["inputs"]["seeded-data"])
    tasks.update(
        content_validation_tasks(
            graph["scripts/content_check.py"],
            registration_content_inputs(graph, seeded_data),
        )
    )
    tasks["agent-standalone-imports"] = standalone_import_task(graph, runtime_sources)
    tasks["doc-index"] = {
        "run": "python3 scripts/doc_index.py",
        "sets": ["commit", "land", "super"],
        "inputs": ["docs/**", "scripts/doc_index.py"],
        "keyed": ["scripts/doc_index.py"],
    }
    unkeyed = restored | content | SHARED_INPUTS | runtime_sources
    audit_schemas(tasks, inventory, content_assignments, e2e_sources, runtime_schemas)
    for name in ("test_release_pickup", "test_region_lands"):
        include_migrate_image(tasks[f"agent-acceptance:{name}"], unkeyed, SHARED_KEY)
    # Proof drains earlier tasks and releases their providers before admitting a solo task.
    native = [name for name, task in tasks.items() if "native-stack" in task.get("needs", [])]
    for name in native:
        task = tasks.pop(name)
        task["keyed"] = [
            *sorted(unkeyed - fixture_content),
            SHARED_KEY,
            f"{SHIPPED}/media/**",
        ]
        tasks[name] = task
    output = {
        "unkeyed": sorted(unkeyed),
        "tasks": tasks,
    }
    (Path(os.environ["PROOF_DECLARATIONS"]) / "python.yaml").write_text(json.dumps(output, indent=2) + "\n")


if __name__ == "__main__":
    main()
