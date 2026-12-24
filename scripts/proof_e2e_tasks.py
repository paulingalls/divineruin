"""Partition the Playwright specs into Proof tasks."""

import shlex
from pathlib import Path

from pack_selection import SHIPPED, content_path
from proof_content_sql import media_asset_keys
from proof_family_selection import E2E_PYTHON
from proof_runtime_inputs import agent_environment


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
            "$seeded-data",
            {"imports-of": "scripts/seed_catalogs.ts"},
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
            content_path(SHIPPED, "**"),
            "!**/*.test.*",
        ]
        if project == "chromium":
            inputs += [
                {"imports-of": "e2e/global-setup.ts"},
                "apps/mobile/src/**",
                "apps/mobile/assets/**",
                f"{SHIPPED}/media/**",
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
        python_helpers = E2E_PYTHON.get(f"e2e:{part}", ())
        if python_helpers:
            inputs += [
                *({"imports-of": helper, "python-path": ["apps/agent"]} for helper in python_helpers),
                "apps/agent/pyproject.toml",
                "apps/agent/uv.lock",
                "apps/agent/.python-version",
            ]
        # Anchors prevent the chromium remainder from also matching home-character.
        filters = " ".join(shlex.quote("/" + p.name.replace(".", r"\.") + "$") for p in files)
        # Prepare Python before Playwright worker fixtures invoke it.
        run = f"bash scripts/proof-e2e.sh {part} --project={project} {filters}"
        tasks[f"e2e:{part}"] = {
            "run": agent_environment(run) if python_helpers else run,
            "sets": ["sprint"],
            "lane": "e2e",
            "needs": ["e2e-stack"],
            "links": [
                "node_modules",
                "e2e/node_modules",
                *(["apps/agent/.venv"] if python_helpers else []),
            ],
            "inputs": inputs,
            "keyed": [media_asset_keys(SHIPPED)] if project == "chromium" else [],
        }
    return tasks
