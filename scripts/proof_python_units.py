"""Declare agent Python unit and standalone import tasks."""

import shlex
from pathlib import Path

from pack_selection import content_path, unit_batches
from proof_runtime_inputs import agent_environment

MEDIA_AUDIO = "games/{divineruin,fixture}/media/sounds/**"

UNIT_DOCUMENTS = [
    "docs/ops/async-activity-reset.md",
    "docs/game_mechanics/game_mechanics_patrons.md",
]


def unit_tasks(restored, shared_key, content):
    tasks = {}
    for pack, files in unit_batches().items():
        targets = shlex.join(files)
        run = (
            f"ALLOW_PAID_TESTS= REQUIRE_REAL_LLM= GAME_PACK_DIR={pack} uv run --frozen --directory apps/agent "
            f"pytest {targets} -q -m 'not acceptance' -n 4 --continue-on-collection-errors"
        )
        name = f"agent-pytest-{pack.rsplit('/', 1)[1]}"
        tasks[name] = {
            "run": agent_environment(run),
            "sets": ["land", "agent-python"],
            "needs": ["agent-db"],
            "links": ["node_modules", "apps/agent/.venv"],
            "inputs": [
                "apps/agent/**",
                "apps/mobile/assets/**",
                MEDIA_AUDIO,
                "apps/mobile/src/global.css",
                "assets/**",
                ".env.example",
                "apps/audio/**",
                "apps/mobile/src/__tests__/fixtures/**",
                "apps/mobile/tsconfig.json",
                "apps/mobile/package.json",
                "apps/mobile/bunfig.toml",
                content_path(pack, "**"),
                "scripts/**/*.py",
                "apps/**/*.{ts,tsx}",
                "packages/**",
                "e2e/**",
                "scripts/**",
                "$stack",
                "$bun-config",
                *UNIT_DOCUMENTS,
            ],
            "keyed": [
                *sorted(restored),
                *sorted(path for path in content if path.startswith(f"{pack}/")),
                *([MEDIA_AUDIO] if any(Path(file).name == "test_audio_bundle_compressed.py" for file in files) else []),
                shared_key,
            ],
        }
    return tasks


def standalone_import_task(graph: dict, runtime_sources: set[str]) -> dict:
    runner = "scripts/agent_standalone_imports.py"
    sources = {path for path in graph if Path(path).parent == Path("apps/agent")}
    closure = {dependency for path in sources for dependency in graph[path]["closure"]}
    runtime_schemas = {"schema/vocabulary.schema.json", "schema/wire/events/world.schema.json"} & runtime_sources
    runtime_schemas.update({"schema/wire/game_event.schema.json", "schema/wire/player_hints.schema.json"})
    return {
        "run": agent_environment(
            f"ALLOW_PAID_TESTS= REQUIRE_REAL_LLM= uv run --frozen --project apps/agent python {runner}"
        ),
        "sets": ["land", "super"],
        "links": ["apps/agent/.venv"],
        "inputs": [
            runner,
            "scripts/proof_python_units.py",
            "apps/agent/**/*.py",
            "schema/**/*.json",
            "apps/agent/pyproject.toml",
            "apps/agent/uv.lock",
            "apps/agent/.python-version",
            ".python-version",  # The agent pin links to the repository pin.
        ],
        "keyed": sorted(sources | closure | runtime_schemas | {runner, "scripts/proof_python_units.py"}),
    }
