"""Apply checked scratch releases for snapshot acceptance."""

import json
from collections.abc import AsyncIterator
from pathlib import Path
from uuid import uuid4

import pytest
from acceptance._seed_snapshot import production_mode, release_history, seed_content
from pack_files import scratch_pack

import db


@pytest.fixture
async def authored_release(
    fresh_migrated_db: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[Path]:
    pack = scratch_pack(tmp_path, monkeypatch)
    monkeypatch.setenv("DATABASE_URL", fresh_migrated_db)
    # Independent databases allocate the same release ids but share the test Valkey.
    monkeypatch.setenv("CONTENT_CACHE_PREFIX", f"release-test-{uuid4().hex}:")
    production_mode(monkeypatch)
    try:
        yield pack
    finally:
        await db.close_all()


async def apply(dsn: str) -> int:
    await seed_content.main()
    return (await release_history(dsn))[-1]["id"]


def replace_row(content: Path, catalog: str, row_id: str, **fields: object) -> dict:
    path = content / f"{catalog}.json"
    rows = json.loads(path.read_text())
    row = next(row for row in rows if row["id"] == row_id)
    row.update(fields)
    path.write_text(json.dumps(rows))
    return row
