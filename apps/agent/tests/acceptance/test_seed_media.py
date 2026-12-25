# proof-family: catalog-seeding
"""Admit authored media through the real content checker and seed command."""

from pathlib import Path

import pytest
from acceptance._seed_snapshot import default_mode as default_mode
from acceptance._seed_snapshot import rows, seed_content
from acceptance.content_plan_state import ROOT, read_catalog, write_catalog
from pack_files import scratch_pack


@pytest.mark.parametrize(
    ("catalog", "identity", "change", "diagnostic"),
    [
        ("audio_manifest", "spell_cast", {"delivery": "elsewhere"}, "/delivery: 'elsewhere' is not one of"),
        ("audio_manifest", "harbor_quiet", {"delivery": None}, "/delivery: required property is missing"),
        ("location_art", "fixture_quay", {"delivery": None}, "/delivery: required property is missing"),
        (
            "audio_manifest",
            "quest_sting",
            {"delivery": "remote"},
            (
                "audio_manifest.json: quest_sting: /delivery: sfx must be bundled",
                "combat_sounds.json: combat_start_stinger: /asset: unknown bundled sfx or texture 'quest_sting'",
            ),
        ),
        (
            "audio_manifest",
            "spell_cast",
            {"delivery": "remote"},
            "action_sounds.json: action_ability: /asset: unknown bundled sfx or texture 'spell_cast'",
        ),
        ("audio_manifest", "water_drip", {"delivery": "remote"}, "/delivery: texture must be bundled"),
        ("audio_manifest", "harbor_quiet", {"bed": None}, "/bed: required property is missing"),
        ("audio_manifest", "harbor_quiet", {"bed": "absent"}, "/bed: unknown bundled soundscape 'absent'"),
        (
            "audio_manifest",
            "harbor_quiet",
            {"bed": "dungeon_ancient_hum"},
            "/bed: unknown bundled soundscape 'dungeon_ancient_hum'",
        ),
        ("audio_manifest", "harbor_quiet", {"bed": "water_drip"}, "/bed: unknown bundled soundscape 'water_drip'"),
        ("audio_manifest", "wind_ruins", {"bed": "wind_ruins"}, "/bed: 'wind_ruins' should not be valid"),
        ("locations", "fixture_quay", {"ambient_sounds": None}, "ambient_sounds: required ambience is missing"),
        (
            "locations",
            "fixture_quay",
            {"ambient_sounds": "water_drip"},
            "ambient_sounds: unknown soundscape in audio manifest 'water_drip'",
        ),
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
            {"asset": "media/sounds/soundscapes/missing.mp3"},
            (
                "audio_manifest.json: harbor_quiet: /asset: cannot read remote asset",
                "locations.json: fixture_quay: ambient_sounds: cannot play soundscape 'harbor_quiet'",
                "locations.json: fixture_inn: ambient_sounds_night: cannot play soundscape 'harbor_quiet'",
            ),
        ),
        (
            "location_art",
            "fixture_quay",
            {"asset": "media/images/locations/missing.png"},
            "/asset: cannot read remote asset",
        ),
        (
            "audio_manifest",
            "harbor_quiet",
            {"asset": str(ROOT / "games/fixture/media/sounds/soundscapes/harbor_quiet.mp3")},
            (
                "audio_manifest.json: harbor_quiet: /asset: expected a .mp3 path under media/sounds",
                "locations.json: fixture_quay: ambient_sounds: cannot play soundscape 'harbor_quiet'",
            ),
        ),
        (
            "audio_manifest",
            "harbor_quiet",
            {"asset": "media/sounds/soundscapes/../soundscapes/harbor_quiet.mp3"},
            "/asset: expected a .mp3 path under media/sounds",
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
        (
            "audio_manifest",
            "harbor_quiet",
            {"kind": "music", "textures": None, "bed": None},
            "/loop: required property is missing",
        ),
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
        ("location_art.json: fixture_path: /asset: remote asset already used by 'fixture_quay'",),
        original,
    )


async def test_seed_refuses_a_picture_symlink_outside_the_pack(
    fresh_migrated_db: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    content = scratch_pack(tmp_path / "pack", monkeypatch)
    monkeypatch.setenv("DATABASE_URL", fresh_migrated_db)
    original = await rows(fresh_migrated_db)
    [row] = read_catalog(content, "location_art")
    picture = content.parent / row["asset"]
    outside = picture.rename(tmp_path / picture.name)
    picture.symlink_to(outside)
    await assert_seed_refusal(
        fresh_migrated_db, capsys, ("location_art.json: fixture_quay: /asset: asset escapes",), original
    )


def test_content_check_admits_levelling_for_non_soundscapes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from content_check import main as check  # type: ignore[import-not-found]

    content = scratch_pack(tmp_path, monkeypatch)
    manifest = read_catalog(content, "audio_manifest")
    shipped = read_catalog(ROOT / "games/divineruin/content", "audio_manifest")
    manifest.append(next(row for row in shipped if row["id"] == "title"))
    for kind in ("music", "sfx", "texture"):
        row = next(row for row in manifest if row["kind"] == kind)
        row["provenance"] = {"levelling": {"method": "ffmpeg volume", "gain_db": 0}}
    write_catalog(content, "audio_manifest", manifest)
    assert check() == 0, capsys.readouterr().out


def test_content_check_admits_mixing_at_the_speech_ceiling(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from content_check import main as check  # type: ignore[import-not-found]

    content = scratch_pack(tmp_path, monkeypatch)
    manifest = read_catalog(content, "audio_manifest")
    harbor = next(row for row in manifest if row["id"] == "harbor_quiet")
    harbor["mixing"] = {"level": 0.75, "duck": 0.8}
    write_catalog(content, "audio_manifest", manifest)
    assert check() == 0, capsys.readouterr().out


async def test_seed_refuses_invalid_mixing(
    fresh_migrated_db: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    content = scratch_pack(tmp_path, monkeypatch)
    monkeypatch.setenv("DATABASE_URL", fresh_migrated_db)
    original = await rows(fresh_migrated_db)
    manifest = read_catalog(content, "audio_manifest")
    harbor = next(row for row in manifest if row["id"] == "harbor_quiet")
    texture = next(row for row in manifest if row["id"] == "water_drip")
    sfx = next(row for row in manifest if row["kind"] == "sfx")
    for row in (texture, sfx):
        row["mixing"] = {"duck": 0}
    gap = {"interval_ms": 1000, "length_ms": 100}
    drift = {"depth": 0.02, "period_ms": 4000}
    invalid = [
        ("null_mixing", None, "/mixing: None is not of type"),
        ("empty", {}, "/mixing: {} should be non-empty"),
        ("extra", {"damp": 0}, "/mixing/damp: unknown property"),
        ("string_level", {"level": "0.5"}, "/mixing/level: '0.5' is not of type"),
        ("string_duck", {"duck": "0.5"}, "/mixing/duck: '0.5' is not of type"),
        ("null_gap", {"dropout": None}, ": None is not of type"),
        ("null_drift", {"drift": None}, ": None is not of type"),
        ("string_depth", {"drift": {**drift, "depth": "0.02"}}, "/depth: '0.02' is not of type"),
        ("zero_level", {"level": 0}, "/mixing/level: 0 is less than or equal to"),
        ("high_level", {"level": 1.1}, "/mixing/level: 1.1 is greater than the maximum"),
        ("negative_duck", {"duck": -0.1}, "/mixing/duck: -0.1 is less than the minimum"),
        ("high_duck", {"duck": 1.1}, "/mixing/duck: 1.1 is greater than the maximum"),
        ("short_interval", {"dropout": {**gap, "interval_ms": 999}}, "/interval_ms: 999 is less than the minimum"),
        ("long_interval", {"dropout": {**gap, "interval_ms": 120001}}, "/interval_ms: 120001 is greater than"),
        ("fractional_interval", {"dropout": {**gap, "interval_ms": 1000.5}}, "/interval_ms: 1000.5 is not"),
        ("zero_length", {"dropout": {**gap, "length_ms": 0}}, "/length_ms: 0 is less than the minimum"),
        ("long_length", {"dropout": {**gap, "length_ms": 3001}}, "/length_ms: 3001 is greater than"),
        ("fractional_length", {"dropout": {**gap, "length_ms": 1.5}}, "/length_ms: 1.5 is not"),
        ("missing_interval", {"dropout": {"length_ms": 1}}, "/interval_ms: required property is missing"),
        ("missing_length", {"dropout": {"interval_ms": 1000}}, "/length_ms: required property is missing"),
        ("extra_gap", {"dropout": {**gap, "extra": 0}}, "/extra: unknown property"),
        ("zero_depth", {"drift": {**drift, "depth": 0}}, "/depth: 0 is less than or equal to"),
        ("high_depth", {"drift": {**drift, "depth": 0.06}}, "/depth: 0.06 is greater than"),
        ("short_period", {"drift": {**drift, "period_ms": 3999}}, "/period_ms: 3999 is less than"),
        ("long_period", {"drift": {**drift, "period_ms": 120001}}, "/period_ms: 120001 is greater than"),
        ("fractional_period", {"drift": {**drift, "period_ms": 4000.5}}, "/period_ms: 4000.5 is not"),
        ("missing_depth", {"drift": {"period_ms": 4000}}, "/depth: required property is missing"),
        ("missing_period", {"drift": {"depth": 0.02}}, "/period_ms: required property is missing"),
        ("extra_drift", {"drift": {**drift, "extra": 0}}, "/extra: unknown property"),
        ("closed_gap", {"dropout": {**gap, "length_ms": 1000}}, "/length_ms: must be less than interval_ms"),
        ("unit_level", {"level": 1, "duck": 0.61}, "/mixing/duck: gain under speech must be at most 0.60"),
        ("default_level", {"duck": 1}, "/mixing/duck: gain under speech must be at most 0.60"),
        ("combined_gain", {"level": 0.9, "duck": 0.7}, "/mixing/duck: gain under speech must be at most 0.60"),
    ]
    expected = [
        f"audio_manifest.json: {row['id']}: /mixing: {{'duck': 0}} should not be valid" for row in (texture, sfx)
    ]
    for identity, mixing, diagnostic in invalid:
        manifest.append({**harbor, "id": identity, "mixing": mixing})
        if mixing and "dropout" in mixing:
            diagnostic = f"/mixing/dropout{diagnostic}"
        if mixing and "drift" in mixing:
            diagnostic = f"/mixing/drift{diagnostic}"
        expected.append(f"audio_manifest.json: {identity}: {diagnostic}")
    write_catalog(content, "audio_manifest", manifest)
    await assert_seed_refusal(fresh_migrated_db, capsys, tuple(expected), original)
