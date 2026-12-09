"""Generate per-file deterministic acceptance tasks and shared-file representatives."""

import ast
import json
import os
import shlex
import subprocess
from pathlib import Path

from game_pack import pack_input
from pack_prompt_census import PROMPT_MODULES
from proof_content_sql import content_check_task
from proof_coverage_map import COLLECTOR, OUTPUT_ENV, load_map
from proof_family_selection import (
    E2E_PYTHON,
    SHARED_INPUTS,
    SYNTHETIC,
    audit_content,
    audit_selection,
    content_inventory,
    load_families,
    select_content,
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
from proof_runtime_inputs import (
    CONFIG,
    LAUNCHES,
    agent_environment,
    assign_runtime,
    calls,
)
from proof_source_cache import source_ast, source_text

ROOT = Path.cwd()
TESTS = Path("apps/agent/tests/acceptance")
ROOTS = ["apps/agent", "apps/agent/tests", "scripts"]
CONFTESTS = ["apps/agent/tests/conftest.py", str(TESTS / "conftest.py")]
PAID = {"real_llm", "openai_real_llm", "live_voice"}
RUNTIME_DOCUMENTS = {
    "agent-acceptance:test_ops_async_reset_runbook": ["docs/ops/async-activity-reset.md"],
    "agent-pytest": [
        "docs/ops/async-activity-reset.md",
        "docs/game_mechanics/game_mechanics_patrons.md",
    ],
}
# Registered-tool tests reach their feature modules through packet dispatch.
REGISTERED_TOOL_READERS = {
    "agent-acceptance:test_retreat": "apps/agent/combat_retreat.py",
}
SHARED_KEY = "packages/shared/**/*.{ts,tsx,json}"
PROVIDER_DRIVER = {"scripts/proof_acceptance_stack.py"}
MARKERS = "acceptance and not real_llm and not openai_real_llm and not live_voice"


def paid_only(path):
    value = None
    for node in source_ast(str(path)).body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "pytestmark" for t in node.targets):
            if value is not None:
                raise ValueError(f"{path}: unsupported pytestmark reassignment")
            value = node.value
        elif (
            isinstance(node, (ast.AnnAssign, ast.AugAssign))
            and isinstance(node.target, ast.Name)
            and node.target.id == "pytestmark"
        ):
            raise ValueError(f"{path}: unsupported pytestmark assignment")
    if value is None:
        return False
    markers = value.elts if isinstance(value, (ast.List, ast.Tuple)) else [value]
    names = set()
    for marker in markers:
        target = marker.func if isinstance(marker, ast.Call) else marker
        if not (
            isinstance(target, ast.Attribute)
            and isinstance(target.value, ast.Attribute)
            and target.value.attr == "mark"
            and isinstance(target.value.value, ast.Name)
            and target.value.value.id == "pytest"
        ):
            raise ValueError(f"{path}: unsupported pytestmark expression")
        names.add(target.attr)
    return bool(names & PAID)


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


def e2e_tasks():
    specs = sorted(Path("e2e/specs").glob("*.e2e.ts"))
    groups = {
        "home-character": (
            "chromium",
            [p for p in specs if p.name == "home-character.e2e.ts"],
        ),
        "chromium": (
            "chromium",
            [p for p in specs if not p.name.startswith("web-") and p.name != "home-character.e2e.ts"],
        ),
        "web": (
            "web",
            [p for p in specs if p.name.startswith("web-") and p.name != "web-production.e2e.ts"],
        ),
        "web-lighthouse": (
            "web-lighthouse",
            [p for p in specs if p.name == "web-production.e2e.ts"],
        ),
    }
    # Proof coverage counts Python source readers too; require E2E execution ownership here.
    declared = sorted(p for _, files in groups.values() for p in files)
    if declared != sorted(Path("e2e/specs").glob("*.e2e.ts")):
        raise ValueError("E2E partitions must cover every spec exactly once")
    tasks = {}
    for part, (project, files) in groups.items():
        if not files:
            raise ValueError(f"empty e2e partition: {part}")
        inputs = [
            *[{"imports-of": str(p)} for p in files],
            {"imports-of": "e2e/playwright.config.ts"},
            "$stack",
            "$bun-config",
            "scripts/proof-e2e.sh",
            "scripts/proof-db-clone.ts",
            "e2e/package.json",
            "e2e/bun.lock",
            "e2e/tsconfig.json",
            "apps/server/src/**",
            "apps/server/package.json",
            "apps/server/tsconfig.json",
            "apps/server/bunfig.toml",
            "packages/**",
            "$e2e-home-character-represents",
            pack_input("**"),
            "!**/*.test.*",
        ]
        if project == "chromium":
            inputs += [
                {"imports-of": "e2e/global-setup.ts"},
                "apps/mobile/src/**",
                "apps/mobile/assets/**",
                "apps/mobile/app.json",
                "apps/mobile/package.json",
                "apps/mobile/tsconfig.json",
                "apps/mobile/metro.config.js",
                "assets/**",
                ".watchmanconfig",
                "!apps/mobile/src/__tests__/**",
            ]
        else:
            inputs += [
                "apps/web/src/**",
                "apps/web/scripts/**",
                "apps/web/public/**",
                "apps/web/index.html",
                "apps/web/package.json",
                "apps/web/tsconfig.json",
            ]
        if part == "chromium":
            inputs += [
                *({"imports-of": helper, "python-path": ["apps/agent"]} for helper in E2E_PYTHON),
                "apps/agent/pyproject.toml",
                "apps/agent/uv.lock",
                "apps/agent/.python-version",
            ]
        # Anchors prevent the chromium remainder from also matching home-character.
        filters = " ".join(shlex.quote("/" + p.name.replace(".", r"\.") + "$") for p in files)
        # chromium specs read the Python inventory projection; a cold per-sandbox venv build
        # inside their synchronous spawn exhausted the 120 s test budget (sprint close 11-04, 11-06).
        python = part == "chromium"
        run = f"bash scripts/proof-e2e.sh {part} --project={project} {filters}"
        tasks[f"e2e:{part}"] = {
            "run": agent_environment(run) if python else run,
            "sets": ["sprint"],
            "lane": "e2e",
            "needs": ["e2e-stack"],
            "links": [
                "node_modules",
                "e2e/node_modules",
                *(["apps/agent/.venv"] if python else []),
            ],
            "inputs": inputs,
            "keyed": [
                *([SHARED_KEY] if part == "home-character" else []),
            ],
        }
    return tasks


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
    tests = [Path(p) for p in tracked(str(TESTS), suffix=".py") if Path(p).name.startswith("test_")]
    paid = {str(p) for p in tests if paid_only(p)}
    entries = [str(p) for p in tests if str(p) not in paid]
    if len({Path(p).stem for p in entries}) != len(entries):
        raise ValueError("duplicate acceptance stems")
    return {path: partitions(path) for path in entries}


def main():
    bun_tasks = json.loads(source_text("scripts/proof-bun-tasks.json"))
    subprocess.run(
        ["bun", "scripts/proof-bun-ownership.ts"],
        input=json.dumps(
            {
                name: {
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
    paths = tracked("apps/agent", "scripts", suffix=".py")
    paths.extend(E2E_PYTHON)
    result = subprocess.run(
        ["bun", "scripts/proof-python-closure.ts"],
        input=json.dumps(
            {
                "paths": paths,
                "launches": sorted({r for roots in LAUNCHES.values() for r in roots}),
            }
        ),
        text=True,
        capture_output=True,
        check=True,
    )
    resolved = json.loads(result.stdout)
    graph = resolved["graph"]
    sources = set(paths) - set(E2E_PYTHON)
    data = data_inventory()
    restored = sources | data | NON_PYTHON
    shared_key = sorted(
        p for suffix in (".ts", ".tsx", ".json") for p in tracked("packages/shared", suffix=suffix) if p not in data
    )
    tasks = e2e_tasks()
    tasks["e2e:home-character"]["keyed"] = list(shared_key)
    e2e = {
        name: [
            item["imports-of"]
            for item in task["inputs"]
            if isinstance(item, dict) and item["imports-of"].startswith("e2e/specs/")
        ]
        for name, task in tasks.items()
    }
    acceptance = {}
    for path, parts in acceptance_partitions().items():
        conftests = [
            str(p / "conftest.py")
            for p in Path(path).parents
            if str(p).startswith(str(TESTS)) and (p / "conftest.py").exists()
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
            pack_input("**"),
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
            "sets": ["sprint"],
            "needs": ["acceptance-stack"],
            "links": ["node_modules", "apps/agent/.venv"],
            "inputs": inputs,
            "keyed": [p for p in CONFIG if p.startswith("packages/shared/")] if configuration else [],
        }
        for suffix, selector, expression in parts:
            name = acceptance_name(path, suffix)
            target = path.removeprefix("apps/agent/") + selector
            run = (
                "ALLOW_PAID_TESTS= REQUIRE_REAL_LLM= uv run --frozen --directory apps/agent "
                f"python ../../{COLLECTOR} {shlex.quote(name)} {shlex.quote(target)} -q -m '{MARKERS}'{expression}"
            )
            tasks[name] = {
                **task,
                "run": agent_environment(run),
                "inputs": [*inputs, COLLECTOR],
                "keyed": [*task["keyed"], COLLECTOR],
            }
            acceptance[name] = path
    for (
        name,
        task,
    ) in bun_tasks.items():  # Retain full Bun keys under the root unkeyed policy.
        tasks[name] = {**task, "keyed": [*sorted(restored), SHARED_KEY]}
        if "apps/agent/.venv" in task.get("links", []):
            prefix, separator, run = task["run"].partition(" && ")
            if prefix != "uv sync --project apps/agent --frozen" or not separator:
                raise ValueError(f"{name}: expected agent environment setup")
            tasks[name]["run"] = agent_environment(run)
    tasks["agent-pytest"] = {
        "run": agent_environment(
            "ALLOW_PAID_TESTS= REQUIRE_REAL_LLM= uv run --frozen --directory apps/agent pytest tests/ -q -m 'not acceptance' -n 8"
        ),
        "sets": ["land"],
        "needs": ["agent-db"],
        "links": ["node_modules", "apps/agent/.venv"],
        "inputs": [
            "apps/agent/**",
            "apps/mobile/assets/**",
            "apps/mobile/src/global.css",
            "assets/**",
            ".env.example",
            "apps/audio/**",
            "apps/mobile/src/__tests__/fixtures/**",
            "apps/mobile/tsconfig.json",
            "apps/mobile/package.json",
            "apps/mobile/bunfig.toml",
            pack_input("**"),
            "scripts/**/*.py",
            "apps/**/*.{ts,tsx}",
            "packages/**",
            "e2e/**",
            "scripts/**",
            "$stack",
            "$bun-config",
        ],
        "keyed": [*sorted(restored), SHARED_KEY],
    }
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
            if path in graph and graph[path].get("reason"):
                # Preserve conservative delivery; family assignments below control source keys.
                expanded += [*graph[path]["closure"], "apps/agent/**/*.py"]
            else:
                expanded.append(item)
        task["inputs"] = [
            *expanded,
            "$documentation-exclusions",
            *RUNTIME_DOCUMENTS.get(name, []),
        ]
    content = content_inventory()
    families = load_families(content)
    inventory = task_inventory(acceptance, e2e, graph, families)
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
    fixture_task = tasks["agent-acceptance:test_fixture_pack"]
    fixture_reads = sorted(families["catalog-seeding"]["reads"] - content)
    fixture_task["inputs"] += fixture_reads
    for name in tasks.keys() - inventory.keys():
        tasks[name]["keyed"] += sorted(content | SHARED_INPUTS)
    runtime_sources = assign_runtime(tasks, inventory, resolved["runtime"])
    for name in tasks.keys() - acceptance.keys():
        # Restore only contribution: the original inputs still decide delivery.
        tasks[name]["keyed"] += sorted(runtime_sources - set(shared_key) - content - SHARED_INPUTS - restored)
    audit_nonempty(
        tasks,
        {p for p in sources if p.startswith("apps/agent/tests/")} | NON_PYTHON | data,
        json.loads(source_text("proof.yaml"))["inputs"],
        graph,
    )
    checker = graph["scripts/content_check.py"]
    tasks["content-check"] = content_check_task(checker)
    tasks["content-check-fixture"] = content_check_task(checker, pack="games/fixture")
    tasks["pack-prompt-census"] = {
        "run": "python3 scripts/pack_prompt_census.py --expect 0",
        "sets": ["commit", "land", "super"],
        "inputs": [
            "scripts/pack_prompt_census.py",
            "scripts/game_pack.py",
            *(f"apps/agent/{module}.py" for module in PROMPT_MODULES),
            pack_input("*.json"),
        ],
    }
    tasks["doc-index"] = {
        "run": "python3 scripts/doc_index.py",
        "sets": ["commit", "land", "super"],
        "inputs": ["docs/**", "scripts/doc_index.py"],
        "keyed": ["scripts/doc_index.py"],
    }
    unkeyed = restored | content | SHARED_INPUTS | runtime_sources
    # Proof drains earlier tasks and releases their providers before admitting a solo task.
    native = tasks.pop("native-maestro")
    native["keyed"] = [*sorted(unkeyed), SHARED_KEY]
    tasks["native-maestro"] = native
    output = {
        "unkeyed": sorted(unkeyed),
        "tasks": tasks,
    }
    (Path(os.environ["PROOF_DECLARATIONS"]) / "python.yaml").write_text(json.dumps(output, indent=2) + "\n")


if __name__ == "__main__":
    main()
