"""Admit authored media through the real content checker and seed command."""

import hashlib
from pathlib import Path

import pytest
from acceptance._seed_snapshot import default_mode as default_mode
from acceptance._seed_snapshot import rows, seed_content
from acceptance.content_plan_state import ROOT, read_catalog, write_catalog
from pack_files import scratch_pack

PROLOGUE = (ROOT / "assets/audio/prologue.mp3").read_bytes()


@pytest.mark.parametrize(
    ("catalog", "identity", "change", "diagnostic"),
    [
        ("locations", "fixture_quay", {"ambient_sounds": None}, "ambient_sounds: required ambience is missing"),
        (
            "locations",
            "fixture_quay",
            {"ambient_sounds_night": None},
            "ambient_sounds_night: required ambience is missing",
        ),
        (
            "audio_manifest",
            "harbor_quiet",
            {"asset": None},
            (
                "audio_manifest.json: harbor_quiet: /asset: required property is missing",
                "locations.json: fixture_quay: ambient_sounds: unknown soundscape in audio manifest 'harbor_quiet'",
            ),
        ),
        (
            "audio_manifest",
            "harbor_quiet",
            {"asset": "apps/mobile/assets/sounds/missing.mp3"},
            (
                "audio_manifest.json: harbor_quiet: /asset: cannot read bundled asset",
                "locations.json: fixture_quay: ambient_sounds: cannot play soundscape 'harbor_quiet'",
                "locations.json: fixture_inn: ambient_sounds_night: cannot play soundscape 'harbor_quiet'",
            ),
        ),
        (
            "location_art",
            "fixture_quay",
            {"asset": "apps/mobile/assets/images/locations/missing.png"},
            "/asset: cannot read bundled asset",
        ),
        (
            "audio_manifest",
            "harbor_quiet",
            {"asset": str(ROOT / "apps/mobile/assets/sounds/soundscapes/harbor_quiet.mp3")},
            (
                "audio_manifest.json: harbor_quiet: /asset: expected a .mp3 path under apps/mobile/assets/sounds",
                "locations.json: fixture_quay: ambient_sounds: cannot play soundscape 'harbor_quiet'",
            ),
        ),
        (
            "audio_manifest",
            "harbor_quiet",
            {
                "asset": "apps/mobile/assets/sounds/../../../../assets/audio/prologue.mp3",
                "sha256": hashlib.sha256(PROLOGUE).hexdigest(),
                "size_bytes": len(PROLOGUE),
            },
            "/asset: expected a .mp3 path under apps/mobile/assets/sounds",
        ),
        ("audio_manifest", "harbor_quiet", {"sha256": "0" * 64}, "/sha256: expected "),
        ("location_art", "fixture_quay", {"size_bytes": 1}, "/size_bytes: expected "),
        ("audio_manifest", "harbor_quiet", {"duration_ms": 0}, "/duration_ms: 0 is less than the minimum"),
        (
            "audio_manifest",
            "harbor_quiet",
            {"textures": [{"texture_id": "absent", "min_interval": 1, "max_interval": 2, "volume_scale": 0.6}]},
            "/textures/0/texture_id: unknown bundled texture 'absent'",
        ),
        (
            "audio_manifest",
            "harbor_quiet",
            {"textures": [{"texture_id": "harbor_quiet", "min_interval": 1, "max_interval": 2, "volume_scale": 0.6}]},
            "/textures/0/texture_id: unknown bundled texture 'harbor_quiet'",
        ),
        (
            "audio_manifest",
            "harbor_quiet",
            {"textures": [{"texture_id": "water_drip", "min_interval": 2, "max_interval": 1, "volume_scale": 0.6}]},
            "/textures/0/max_interval: must be at least min_interval",
        ),
        ("location_art", "fixture_quay", {"id": "missing_place"}, "/id: unknown location 'missing_place'"),
        (
            "audio_manifest",
            "spell_cast",
            {"kind": "soundscape", "textures": []},
            "action_sounds.json: action_ability: /asset: unknown bundled sfx or texture 'spell_cast'",
        ),
        ("audio_manifest", "harbor_quiet", {"textures": None}, "/textures: required property is missing"),
        ("audio_manifest", "harbor_quiet", {"kind": "music", "textures": None}, "/loop: required property is missing"),
        ("audio_manifest", "harbor_quiet", {"duration_ms": None}, "/duration_ms: required property is missing"),
        (
            "audio_manifest",
            "harbor_quiet",
            {"textures": [{"texture_id": "water_drip", "min_interval": 0, "max_interval": 2, "volume_scale": 0.6}]},
            "/textures/0/min_interval: 0 ",
        ),
        (
            "audio_manifest",
            "harbor_quiet",
            {"textures": [{"texture_id": "water_drip", "min_interval": 1, "max_interval": 2, "volume_scale": 5}]},
            "/textures/0/volume_scale: 5 ",
        ),
        (
            "audio_manifest",
            "harbor_quiet",
            {"textures": [{"texture_id": "water_drip", "min_interval": 1, "max_interval": 2, "volume_scale": -1}]},
            "/textures/0/volume_scale: -1 ",
        ),
        (
            "audio_manifest",
            "harbor_quiet",
            {"generation.prompt": None},
            "/generation/prompt: required property is missing",
        ),
        (
            "audio_manifest",
            "harbor_quiet",
            {"generation": None},
            "/generation: required property is missing",
        ),
        (
            "audio_manifest",
            "harbor_quiet",
            {"generation.prompt": " \t"},
            "/generation/prompt: ' \\t' does not match",
        ),
        ("audio_manifest", "harbor_quiet", {"loop": False}, "/loop: False should not be valid"),
        ("audio_manifest", "water_drip", {"textures": []}, "/textures: [] should not be valid"),
        ("location_art", "fixture_quay", {"sha256": None}, "/sha256: required property is missing"),
        ("location_art", "fixture_quay", {"size_bytes": None}, "/size_bytes: required property is missing"),
    ],
)
async def test_seed_refuses_invalid_media(
    fresh_migrated_db: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    catalog: str,
    identity: str,
    change: dict,
    diagnostic: str | tuple[str, ...],
) -> None:
    content = scratch_pack(tmp_path, monkeypatch)
    monkeypatch.setenv("DATABASE_URL", fresh_migrated_db)
    original = await rows(fresh_migrated_db)
    catalog_rows = read_catalog(content, catalog)
    row = next(row for row in catalog_rows if row["id"] == identity)
    for field, value in change.items():
        parent, dot, child = field.partition(".")
        target, key = (row[parent], child) if dot else (row, parent)
        if value is None:
            del target[key]
        else:
            target[key] = value
    write_catalog(content, catalog, catalog_rows)
    if isinstance(diagnostic, str):
        expected = (diagnostic if ".json: " in diagnostic else f"{catalog}.json: {row['id']}: {diagnostic}",)
    else:
        expected = diagnostic
    await assert_seed_refusal(fresh_migrated_db, capsys, expected, original)


async def assert_seed_refusal(
    dsn: str, capsys: pytest.CaptureFixture[str], expected: tuple[str, ...], original: dict
) -> None:
    from content_check import main as check  # type: ignore[import-not-found]

    assert check() == 1
    output = capsys.readouterr().out
    for message in expected:
        assert message in output
    with pytest.raises(SystemExit) as refusal:
        await seed_content.main()
    assert refusal.value.code == 1
    output = capsys.readouterr().out
    for message in expected:
        assert message in output
    assert await rows(dsn) == original


async def test_seed_refuses_two_picture_rows_for_one_file(
    fresh_migrated_db: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    content = scratch_pack(tmp_path, monkeypatch)
    monkeypatch.setenv("DATABASE_URL", fresh_migrated_db)
    original = await rows(fresh_migrated_db)
    art = read_catalog(content, "location_art")
    write_catalog(content, "location_art", [*art, {**art[0], "id": "fixture_path"}])
    await assert_seed_refusal(
        fresh_migrated_db,
        capsys,
        ("location_art.json: fixture_path: /asset: bundled asset already used by 'fixture_quay'",),
        original,
    )
