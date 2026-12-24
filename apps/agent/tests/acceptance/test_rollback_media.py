"""Roll back authored world changes while retaining deployed media."""

import hashlib
import json
from pathlib import Path

import asyncpg
import pytest
from acceptance.content_plan_state import ROOT, read_catalog, write_catalog
from acceptance.release_rollback_cli import rollback
from acceptance.release_rollback_world import ANNEX, QUAY, add_place
from acceptance.release_snapshot_fixtures import apply, replace_row
from acceptance.release_snapshot_fixtures import authored_release as authored_release


@pytest.mark.parametrize("legacy", [True, False], ids=["before-media-catalogs", "before-sound-swap"])
async def test_rollback_preserves_current_media(
    authored_release: Path, fresh_migrated_db: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, legacy: bool
) -> None:
    from content_release import digest  # type: ignore[import-not-found]

    pictures = read_catalog(authored_release, "location_art")
    if legacy:
        write_catalog(authored_release, "location_art", [])
    first = await apply(fresh_migrated_db)
    old_spear = next(row for row in read_catalog(authored_release, "items") if row["id"] == "spear_common")
    replace_row(authored_release, "items", "spear_common", name="Latest spear")
    add_place(authored_release, connected=False)
    pictures[0]["id"] = ANNEX
    write_catalog(authored_release, "location_art", pictures)
    latest = await apply(fresh_migrated_db)
    conn = await asyncpg.connect(fresh_migrated_db)
    try:
        # The older receipt describes files no longer deployed in this checkout.
        old = json.loads(await conn.fetchval("SELECT catalogs FROM content_releases WHERE id=$1", first))
        if legacy:
            del old["location_art.json"]
            for location in old["locations.json"]:
                del location["ambient_sounds"]
                del location["ambient_sounds_night"]
            for audio in old["audio_manifest.json"]:
                for field in ("sha256", "size_bytes", "duration_ms", "loop", "textures"):
                    audio.pop(field, None)
                if audio["kind"] == "texture":
                    audio["kind"] = "sfx"
        else:
            bed = next(row for row in old["audio_manifest.json"] if row["id"] == "harbor_quiet")
            previous_file = (ROOT / "apps/mobile/assets/sounds/music/wonder.mp3").read_bytes()
            bed.update(
                sha256=hashlib.sha256(previous_file).hexdigest(), size_bytes=len(previous_file), duration_ms=30_000
            )
        await conn.execute(
            "UPDATE content_releases SET catalogs=$2, hash=$3 WHERE id=$1", first, json.dumps(old), digest(old)
        )

        output = tmp_path / "rollback.json"
        result = rollback(first, output, f"{ANNEX}={QUAY}")
        assert result.returncode == 0, result.stderr
        monkeypatch.setenv("CONTENT_RELEASE", str(output))
        rolled_back = await apply(fresh_migrated_db)
        assert rolled_back > latest
        row = await conn.fetchval("SELECT data FROM locations WHERE id=$1", ANNEX)
        assert json.loads(row)["retired"] == {"successor": QUAY}
        row = await conn.fetchval("SELECT data FROM items WHERE id=$1", old_spear["id"])
        assert json.loads(row) == old_spear
        receipt = json.loads(await conn.fetchval("SELECT catalogs FROM content_releases WHERE id=$1", rolled_back))
        for catalog in ("audio_manifest", "location_art"):
            expected = {row["id"]: row for row in read_catalog(authored_release, catalog)}
            assert {row["id"]: row for row in receipt[f"{catalog}.json"]} == expected
            actual = await conn.fetch(f"SELECT id, data FROM {catalog}")
            assert {row["id"]: json.loads(row["data"]) for row in actual} == expected
    finally:
        await conn.close()
