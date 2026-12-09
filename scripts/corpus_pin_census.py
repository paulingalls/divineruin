"""List fixed shipped-catalog expectations in the test tree."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

from corpus_pin_python import PythonCensus

ROOT = Path(__file__).resolve().parents[1]
TS_TEST = re.compile(r"(?:\.(?:test|spec|e2e)|(?:^|/)test_[^/]+)\.tsx?$")


# Named samples and vocabulary checks that resemble corpus walks in source.
# A changed expression is classified again.
NAMED_EXPECTATIONS = {
    (
        "acceptance/greyvale_finish_line.py",
        "{s['completion_conditions']['type'] for q in quests for s in q['stages']} == "
        "{'location_reached', 'knowledge_acquired', 'combat_completed', 'item_discovered', 'npc_interaction', 'decision_made'}",
    ),  # Fixed quest completion vocabulary exercised by the finish-line harness.
    ("acceptance/test_creature_catalog.py", "for key, pin in SIGNATURE_PINS.items():"),
    ("acceptance/test_creature_catalog.py", "len(matches) == 1"),
    (
        "acceptance/test_inventory_taint_migration.py",
        "for index, statement in enumerate(statements, 1):",
    ),
    (
        "acceptance/test_pack_prompt_session.py",
        "for field in ('example_beat', 'navigation_exit_example', 'navigation_blocked_example', 'travel_example'):",
    ),
    ("creature_spec_pins_hollow_rend_wrack.py", "for key, expected in SPEC.items():"),
    ("creature_spec_pins_hollow_rend_wrack.py", "len(matches) == 1"),
    (
        "creature_spec_pins_hollow_rend_wrack.py",
        "for key, (table_id, expected) in LOOT.items():",
    ),
    ("test_creature_catalog_content.py", "for key in SPEC:"),
    ("test_creature_combat.py", "pytest.mark.parametrize('species', ['rock_viper'])"),
    ("test_creature_spec_pins_hollow_named.py", "for key in SPEC:"),
    ("test_item_effects_content.py", "for item_id in DESCRIPTION_ONLY:"),
    (
        "test_thyra_wild_shape.py",
        "pytest.mark.parametrize('archetype', ['druid', 'beastcaller', 'warden'])",
    ),
    ("test_travel_content.py", "for loc_id in _TERRAIN_EXEMPLARS:"),
}


def is_named_expectation(pin: str) -> bool:
    location, _, comparison = pin.split(": ", 2)
    path, _ = location.rsplit(":", 1)
    expression, _, _ = comparison.rpartition(" [")
    relative = Path(path)
    agent_tests = Path("apps/agent/tests")
    return (
        relative.is_relative_to(agent_tests)
        and (
            str(relative.relative_to(agent_tests)),
            expression,
        )
        in NAMED_EXPECTATIONS
    )


def inventory() -> tuple[dict[Path, str], list[Path], dict[Path, object]]:
    paths = (
        subprocess.check_output(
            ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
            cwd=ROOT,
        )
        .decode()
        .split("\0")
    )
    python = {}
    typescript = []
    data = {}
    for path in sorted({Path(name) for name in paths if name}):
        if any(
            part in {"node_modules", ".venv", "dist", "build", "coverage", "flake-artifacts"} for part in path.parts
        ):
            continue
        if path.suffix == ".py" and (
            "tests" in path.parts or path.name.startswith("test_") or path.parts[0] == "scripts"
        ):
            python[path] = (ROOT / path).read_text()
        if path.suffix in {".ts", ".tsx"} and path.parts[0] in {
            "apps",
            "packages",
            "scripts",
            "e2e",
        }:
            (ROOT / path).read_text()
            typescript.append(path)
        if path.suffix == ".json" and (
            "fixtures" in path.parts or path.parts[:3] == ("games", "divineruin", "content")
        ):
            data[path] = json.loads((ROOT / path).read_text())
    return python, typescript, data


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--expect", type=int)
    args = parser.parse_args()
    try:
        python, typescript, data = inventory()
        py_tests = sum(path.name.startswith("test_") for path in python)
        ts_tests = sum(bool(TS_TEST.search(str(path))) for path in typescript)
        if not py_tests or not ts_tests:
            raise ValueError(f"empty test inventory (Python {py_tests}, TypeScript {ts_tests})")
        if not any(path.parts[:3] == ("games", "divineruin", "content") for path in data):
            raise ValueError("empty shipped catalog inventory")
        pins = PythonCensus(python, data).scan()
        scan = subprocess.run(
            ["bun", "scripts/corpus_pin_typescript.ts"],
            cwd=ROOT,
            input=json.dumps([str(path) for path in typescript]),
            text=True,
            capture_output=True,
            check=False,
        )
        if scan.returncode:
            raise ValueError(scan.stderr.strip() or f"Bun scanner exited {scan.returncode}")
        pins.extend(json.loads(scan.stdout))
        pins = list(dict.fromkeys(pin for pin in pins if not is_named_expectation(pin)))
    except (OSError, ValueError, SyntaxError, subprocess.CalledProcessError) as error:
        print(f"Corpus pin census: {error}", file=sys.stderr)
        return 2
    for pin in sorted(pins):
        print(pin)
    print(f"Test inventory: {py_tests} Python, {ts_tests} TypeScript; corpus pins: {len(pins)}")
    return int(args.expect is not None and args.expect != len(pins))


if __name__ == "__main__":
    sys.exit(main())
