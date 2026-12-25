"""Invoke the rollback operator from an acceptance test."""

import json
import subprocess
import sys
from pathlib import Path
from typing import cast

import asyncpg

ROOT = Path(__file__).resolve().parents[4]


def rollback(target: int, output: Path, *successors: str) -> subprocess.CompletedProcess[str]:
    flags = [argument for mapping in successors for argument in ("--successor", mapping)]
    return subprocess.run(
        [sys.executable, "scripts/content_release.py", "rollback", "--to", str(target), "--out", str(output), *flags],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )


async def assert_receipt_integrity(conn: asyncpg.Connection, first: int, third: int, path: Path) -> None:
    original = path.read_bytes()
    absent = rollback(third + 1, path)
    assert absent.returncode == 1
    assert f"content release {third + 1}: receipt does not exist" in absent.stderr
    for release_id in (first, third):
        catalogs = cast(str, await conn.fetchval("SELECT catalogs FROM content_releases WHERE id=$1", release_id))
        await conn.execute("UPDATE content_releases SET catalogs=NULL WHERE id=$1", release_id)
        missing = rollback(first, path)
        assert missing.returncode == 1
        assert f"content release {release_id}: no stored catalogs" in missing.stderr
        tampered = json.loads(catalogs)
        tampered["items.json"][0]["name"] += " tampered"
        await conn.execute("UPDATE content_releases SET catalogs=$2 WHERE id=$1", release_id, json.dumps(tampered))
        corrupt = rollback(first, path)
        assert corrupt.returncode == 1
        assert f"content release {release_id}: content release hash mismatch" in corrupt.stderr
        await conn.execute("UPDATE content_releases SET catalogs=$2 WHERE id=$1", release_id, catalogs)
    assert path.read_bytes() == original
