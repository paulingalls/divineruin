# proof-family: catalog-seeding
"""Compose and apply runnable rollback artifacts across media delivery changes."""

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


@pytest.mark.parametrize("legacy", [True, False], ids=["before-media-delivery", "remote-replacement"])
async def test_rollback_restores_remote_and_preserves_bundle(
    authored_release: Path, fresh_migrated_db: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, legacy: bool
) -> None:
    from content_release import digest  # type: ignore[import-not-found]

    pack = authored_release.parent
    old_art = read_catalog(authored_release, "location_art")[0]
    picture = pack / old_art["asset"]
    previous = picture.read_bytes()
    audio = read_catalog(authored_release, "audio_manifest")
    shipped = ROOT / "games/divineruin"
    music = read_catalog(shipped / "content", "audio_manifest")
    title, wonder = (next(row for row in music if row["id"] == key) for key in ("title", "wonder"))
    wonder_file = pack / wonder["asset"]
    wonder_file.parent.mkdir(parents=True)
    wonder_file.write_bytes((shipped / wonder["asset"]).read_bytes())
    write_catalog(authored_release, "audio_manifest", [*audio, title, wonder])

    other = shipped / "media/images/locations/greyvale_south_road.png"
    other_pixels = other.read_bytes()
    other_asset = picture.with_name(other.name)
    other_asset.write_bytes(other_pixels)
    other_art = dict(
        old_art,
        id="fixture_path",
        asset=str(other_asset.relative_to(pack)),
        sha256=hashlib.sha256(other_pixels).hexdigest(),
        size_bytes=len(other_pixels),
    )
    write_catalog(authored_release, "location_art", [old_art, other_art])

    first = await apply(fresh_migrated_db)
    old_spear = next(row for row in read_catalog(authored_release, "items") if row["id"] == "spear_common")
    replace_row(authored_release, "items", "spear_common", name="Latest spear")
    add_place(authored_release, connected=False)
    alternate = (ROOT / "apps/mobile/assets/images/locations/loading_abstract.png").read_bytes()
    picture.write_bytes(alternate)
    updated_art = dict(old_art, sha256=hashlib.sha256(alternate).hexdigest(), size_bytes=len(alternate))
    added_art = dict(other_art, id=ANNEX)
    write_catalog(authored_release, "location_art", [updated_art, added_art])

    harbor = next(row for row in audio if row["id"] == "harbor_quiet")
    dungeon = next(row for row in audio if row["id"] == "dungeon_ancient_hum")
    harbor_file = pack / harbor["asset"]
    harbor_bytes = harbor_file.read_bytes()
    old_harbor = dict(harbor)
    harbor_file.write_bytes((pack / dungeon["asset"]).read_bytes())
    harbor.update({key: dungeon[key] for key in ("sha256", "size_bytes", "duration_ms")})
    title_bytes = (ROOT / title["asset"]).read_bytes()
    wonder_file.write_bytes(title_bytes)
    audio += [dict(title, delivery="remote", asset=wonder["asset"]), dict(title, id="wonder")]
    next(row for row in audio if row["id"] == "spell_cast")["generation"]["prompt"] = "Current spell cast recipe"
    write_catalog(authored_release, "audio_manifest", audio)
    latest = await apply(fresh_migrated_db)

    if not legacy:
        picture.write_bytes(previous)
        harbor_file.write_bytes(harbor_bytes)
    conn = await asyncpg.connect(fresh_migrated_db)
    try:
        if legacy:
            old = json.loads(await conn.fetchval("SELECT catalogs FROM content_releases WHERE id=$1", first))
            del old["location_art.json"]
            for location in old["locations.json"]:
                del location["ambient_sounds"]
                del location["ambient_sounds_night"]
            for row in old["audio_manifest.json"]:
                row.pop("delivery")
                row.pop("bed", None)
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
        expected_audio = {row["id"]: row for row in audio}
        if not legacy:
            expected_audio["harbor_quiet"] = old_harbor
        expected_art = {old_art["id"]: updated_art if legacy else old_art, ANNEX: added_art}
        if not legacy:
            expected_art[other_art["id"]] = other_art
        for catalog, expected in (("audio_manifest", expected_audio), ("location_art", expected_art)):
            assert {row["id"]: row for row in receipt[f"{catalog}.json"]} == expected
            actual = await conn.fetch(f"SELECT id, data FROM {catalog}")
            assert {row["id"]: json.loads(row["data"]) for row in actual} == expected
    finally:
        await conn.close()
