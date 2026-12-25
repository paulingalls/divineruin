"""Compose and admit a rollback release from an acceptance test."""

import subprocess
import sys
from pathlib import Path

import pytest
from acceptance.release_snapshot_fixtures import apply

ROOT = Path(__file__).resolve().parents[4]


def rollback(target: int, output: Path, *successors: str) -> subprocess.CompletedProcess[str]:
    flags = [argument for mapping in successors for argument in ("--successor", mapping)]
    return subprocess.run(
        [sys.executable, "scripts/content_release.py", "rollback", "--to", str(target), "--out", str(output), *flags],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )


async def admit_rollback(path: Path, dsn: str, monkeypatch: pytest.MonkeyPatch) -> int:
    monkeypatch.setenv("CONTENT_RELEASE", str(path))
    try:
        return await apply(dsn)
    finally:
        monkeypatch.delenv("CONTENT_RELEASE")


def assert_composed(first: int, path: Path, *successors: str) -> str:
    result = rollback(first, path, *successors)
    assert result.returncode == 0, result.stderr
    return result.stdout
