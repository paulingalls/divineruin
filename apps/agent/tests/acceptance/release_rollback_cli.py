"""Invoke the rollback operator from an acceptance test."""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]


def rollback(target: int, output: Path, *successors: str) -> subprocess.CompletedProcess[str]:
    flags = [argument for mapping in successors for argument in ("--successor", mapping)]
    return subprocess.run(
        [sys.executable, "scripts/content_release.py", "rollback", "--to", str(target), "--out", str(output), *flags],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
