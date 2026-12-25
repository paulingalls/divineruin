# proof-family: catalog-seeding
"""Apply checked content artifacts through the seed entry point."""

from __future__ import annotations

import base64
import json
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any, Never

import asyncpg
import pytest
from acceptance._seed_snapshot import default_mode as default_mode
from acceptance._seed_snapshot import rows, seed_content
from pack_files import pack_file, scratch_pack

if TYPE_CHECKING:
    from content_release import ContentRelease  # type: ignore[import-not-found]

ROOT = Path(__file__).resolve().parents[4]


def build_command(output_path: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "scripts/content_release.py", "build", "--out", str(output_path)],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )


def reordered(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: reordered(item) for key, item in reversed(value.items())}
    if isinstance(value, list):
        return [reordered(item) for item in value]
    return value


def changed_leaf(value: Any) -> Any:
    if isinstance(value, dict):
        if not value:
            return {"changed": True}
        for key, item in value.items():
            changed = changed_leaf(item)
            if changed != item:
                return {**value, key: changed}
    if isinstance(value, list):
        if not value:
            return [True]
        for index, item in enumerate(value):
            changed = changed_leaf(item)
            if changed != item:
                return [*value[:index], changed, *value[index + 1 :]]
    if isinstance(value, str):
        return value + " changed"
    if isinstance(value, bool):
        return not value
    if isinstance(value, (int, float)):
        return value + 1
    return value


def test_build_is_canonical(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    content = scratch_pack(tmp_path, monkeypatch)
    monkeypatch.setenv("RELEASE_VERSION", "canonical-build")
    paths = [tmp_path / f"release-{index}.json" for index in range(3)]
    for path in paths[:2]:
        result = build_command(path)
        assert result.returncode == 0, result.stderr
    catalogs = {}
    for source in content.glob("*.json"):
        catalogs[source.name] = json.loads(source.read_text())
        source.write_text(json.dumps(reordered(catalogs[source.name]), indent=3))
    result = build_command(paths[2])
    assert result.returncode == 0, result.stderr
    from content_release import read  # type: ignore[import-not-found]

    first, second, reordered_release = map(read, paths)
    assert first == second == reordered_release
    assert first.catalogs == catalogs
    assert first.version == "canonical-build"


@pytest.fixture(scope="module")
def digest_release() -> ContentRelease:
    from content_release import build  # type: ignore[import-not-found]

    return build(pack_file("").parent, "digest-test")


@pytest.mark.parametrize("filename", sorted(path.name for path in pack_file("").glob("*.json")))
def test_digest_covers_each_catalog(filename: str, digest_release: ContentRelease) -> None:
    from content_release import digest  # type: ignore[import-not-found]

    changed = digest_release.catalogs.copy()
    changed[filename] = changed_leaf(changed[filename])
    assert changed[filename] != digest_release.catalogs[filename], filename
    assert digest(changed) != digest_release.hash


def test_build_refuses_broken_reference_and_preserves_output(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    content = scratch_pack(tmp_path, monkeypatch)
    output = tmp_path / "release.json"
    result = build_command(output)
    assert result.returncode == 0, result.stderr
    saved = output.read_bytes()
    nodes_path = content / "gathering_nodes.json"
    nodes = json.loads(nodes_path.read_text())
    nodes[0]["location_id"] = "missing_release_location"
    nodes_path.write_text(json.dumps(nodes))

    missing_output = tmp_path / "new.json"
    for path in (missing_output, output):
        result = build_command(path)
        assert result.returncode != 0
        assert "unknown location_id 'missing_release_location'" in result.stderr
    assert not missing_output.exists()
    assert output.read_bytes() == saved


async def unexpected_connect(*_args: object) -> Never:
    pytest.fail("release refusal reached database connect")


@pytest.mark.parametrize("rehash", [False, True], ids=["tampered", "invalid-reference"])
async def test_seed_refuses_edited_artifact_before_connect(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], rehash: bool
) -> None:
    from content_release import build, digest, write  # type: ignore[import-not-found]

    path = tmp_path / "release.json"
    write(build(pack_file("").parent, "edited-test"), path)
    artifact = json.loads(path.read_text())
    catalogs = artifact["catalogs"]
    if rehash:
        catalogs["gathering_nodes.json"][0]["location_id"] = "missing_release_location"
    else:
        catalogs["locations.json"][0]["description"] = "Tampered release description"
    actual = digest(catalogs)
    if rehash:
        artifact["hash"] = actual
    path.write_text(json.dumps(artifact))
    monkeypatch.setenv("CONTENT_RELEASE", str(path))
    monkeypatch.setenv("DATABASE_URL", "postgresql://localhost:5432/content-release")
    monkeypatch.setattr(seed_content.asyncpg, "connect", unexpected_connect)
    with pytest.raises(SystemExit) as refusal:
        await seed_content.main()
    assert refusal.value.code == 1
    diagnostic = capsys.readouterr().out
    if rehash:
        assert "unknown location_id 'missing_release_location'" in diagnostic
    else:
        assert f"expected {artifact['hash']}, actual {actual}" in diagnostic


@pytest.mark.parametrize("fault", ["missing", "altered", "bundled"])
async def test_seed_refuses_bad_artifact_bytes_before_connect(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], fault: str
) -> None:
    from content_release import build, digest, write  # type: ignore[import-not-found]

    path = tmp_path / "release.json"
    write(build(pack_file("").parent, "media-test"), path)
    envelope = json.loads(path.read_text())
    if fault == "bundled":
        row = next(row for row in envelope["catalogs"]["audio_manifest.json"] if row["id"] == "wind_ruins")
        row["sha256"] = "0" * 64
        envelope["hash"] = digest(envelope["catalogs"])
        expected = "audio_manifest.json: wind_ruins: /sha256:"
    else:
        row = envelope["catalogs"]["location_art.json"][0]
        key = row["sha256"] + ".png"
        if fault == "missing":
            del envelope["media"][key]
            expected = f"{row['asset']!r}: missing or invalid artifact media {key}"
        else:
            data = base64.b64decode(envelope["media"][key])
            envelope["media"][key] = base64.b64encode(bytes([data[0] ^ 1]) + data[1:]).decode()
            expected = "location_art.json: fixture_quay: /sha256:"
    path.write_text(json.dumps(envelope))
    monkeypatch.setenv("CONTENT_RELEASE", str(path))
    monkeypatch.setenv("DATABASE_URL", "postgresql://localhost:5432/content-release")
    monkeypatch.setattr(seed_content.asyncpg, "connect", unexpected_connect)
    with pytest.raises(SystemExit) as refusal:
        await seed_content.main()
    assert refusal.value.code == 1
    assert expected in capsys.readouterr().out


@pytest.mark.parametrize("variable", ["RELEASE_VERSION", "CONTENT_APPLIED_BY"])
@pytest.mark.parametrize("value", [None, "  "], ids=["missing", "blank"])
async def test_production_requires_metadata_before_connect(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], variable: str, value: str | None
) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql://production.invalid:5432/content")
    monkeypatch.setenv("SEED_PRODUCTION", "1")
    if value is None:
        monkeypatch.delenv(variable)
    else:
        monkeypatch.setenv(variable, value)
    monkeypatch.setattr(seed_content.asyncpg, "connect", unexpected_connect)
    with pytest.raises(SystemExit) as refusal:
        await seed_content.main()
    assert refusal.value.code == 1
    assert f"{variable} must be set for a production seed" in capsys.readouterr().out


async def history(conn: asyncpg.Connection) -> list[asyncpg.Record]:
    return await conn.fetch("SELECT * FROM content_releases ORDER BY id")


def edit_location(content: Path, description: str) -> str:
    path = content / "locations.json"
    locations = json.loads(path.read_text())
    locations[0]["description"] = description
    path.write_text(json.dumps(locations))
    return locations[0]["id"]


async def test_production_applies_artifact_and_appends_each_receipt(
    fresh_migrated_db: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from content_release import build, digest, write  # type: ignore[import-not-found]

    dsn = fresh_migrated_db
    content = scratch_pack(tmp_path, monkeypatch)
    location_id = edit_location(content, "Description from the release")
    release = build(content.parent, "built-release")
    path = tmp_path / "release.json"
    write(release, path)
    edit_location(content, "Description from disk")
    picture = release.catalogs["location_art.json"][0]
    (content.parent / picture["asset"]).write_bytes(b"Different checkout data")
    monkeypatch.setenv("DATABASE_URL", dsn)
    monkeypatch.setenv("SEED_PRODUCTION", "1")
    monkeypatch.setenv("CONTENT_RELEASE", str(path))
    monkeypatch.setenv("CONTENT_APPLIED_BY", "operator@host")
    conn = await asyncpg.connect(dsn)
    try:
        before = await conn.fetchval("SELECT clock_timestamp()")
        await seed_content.main()
        after = await conn.fetchval("SELECT clock_timestamp()")
        assert await conn.fetchval("SELECT data->>'description' FROM locations WHERE id = $1", location_id) == (
            "Description from the release"
        )
        assert (
            await conn.fetchval("SELECT data->>'sha256' FROM location_art WHERE id = $1", picture["id"])
            == (picture["sha256"])
        )
        (first,) = await history(conn)
        assert (first["version"], first["hash"], first["applied_by"]) == (
            release.version,
            release.hash,
            "operator@host",
        )
        assert before <= first["applied_at"] <= after
        assert digest(json.loads(first["catalogs"])) == first["hash"]
        schema = f"content_r{first['id']}"
        assert await conn.fetchval(
            f"SELECT data->>'description' FROM {schema}.locations WHERE id = $1", location_id
        ) == ("Description from the release")
        assert (
            await conn.fetchval(f"SELECT bool_and(level = (data->>'level')::integer) FROM {schema}.creatures") is True
        )
        assert (
            await conn.fetchval(
                "SELECT attgenerated FROM pg_attribute WHERE attrelid = $1::regclass AND attname='level'",
                f"{schema}.creatures",
            )
            == b"s"
        )
        snapshot = await rows(dsn)
        await seed_content.main()
        kept, second = await history(conn)
        assert kept == first
        assert second["id"] != first["id"]
        assert (second["version"], second["hash"], second["applied_by"]) == (
            release.version,
            release.hash,
            "operator@host",
        )
        assert await rows(dsn) == snapshot
    finally:
        await conn.close()


async def test_local_seed_records_defaults(
    fresh_migrated_db: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    scratch_pack(tmp_path, monkeypatch)
    monkeypatch.setenv("DATABASE_URL", fresh_migrated_db)
    monkeypatch.delenv("RELEASE_VERSION")
    monkeypatch.delenv("CONTENT_APPLIED_BY")
    await seed_content.main()
    conn = await asyncpg.connect(fresh_migrated_db)
    try:
        (receipt,) = await history(conn)
        assert (receipt["version"], receipt["applied_by"]) == ("dev", "local")
    finally:
        await conn.close()


async def test_direct_seed_does_not_record_a_release(fresh_migrated_db: str) -> None:
    conn = await asyncpg.connect(fresh_migrated_db)
    try:
        snapshot = seed_content.checked_snapshot()
        for catalog_only in (True, False):
            counts = await seed_content.seed(conn, snapshot=snapshot, catalog_only=catalog_only)
            assert counts["locations"] and await conn.fetchval("SELECT count(*) FROM locations")
            assert await history(conn) == []
    finally:
        await conn.close()


async def test_content_rolls_back_if_receipt_insert_fails(
    fresh_migrated_db: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    content = scratch_pack(tmp_path, monkeypatch)
    monkeypatch.setenv("DATABASE_URL", fresh_migrated_db)
    await seed_content.main()
    before = await rows(
        fresh_migrated_db,
        """
        ALTER TABLE content_releases ADD CONSTRAINT simulated_receipt_failure CHECK (id = 1)
    """,
    )
    conn = await asyncpg.connect(fresh_migrated_db)
    try:
        snapshots = await conn.fetch(
            "SELECT nspname FROM pg_namespace WHERE nspname LIKE 'content_r%' ORDER BY nspname"
        )
        receipts = await history(conn)
        edit_location(content, "A valid change that must roll back")
        with pytest.raises(asyncpg.CheckViolationError, match="simulated_receipt_failure"):
            await seed_content.main()
        assert (
            await conn.fetch("SELECT nspname FROM pg_namespace WHERE nspname LIKE 'content_r%' ORDER BY nspname")
            == snapshots
        )
        assert await history(conn) == receipts
        assert await rows(fresh_migrated_db) == before
    finally:
        await conn.close()
