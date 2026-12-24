"""Every playback source has a manifest row and an authored regeneration prompt."""

from __future__ import annotations

import functools
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from pack_files import pack_file, scratch_pack

# tests/acceptance/<this file> -> parents[3] is the repo's apps/ dir.
_APPS_DIR = Path(__file__).resolve().parents[3]
_REPO_ROOT = _APPS_DIR.parents[0]
_SOUNDS_DIR = _APPS_DIR / "mobile" / "assets" / "sounds"
_MOBILE_DIR = _APPS_DIR / "mobile"
_GENERATOR_PATH = _REPO_ROOT / "scripts" / "audio" / "generate_spell_sfx_stableaudio.py"


pytestmark = pytest.mark.pack_acceptance


@functools.cache
def _registry_sources() -> dict[str, dict[str, str]]:
    bun = shutil.which("bun")
    assert bun is not None, "the mobile registry emitter requires Bun"
    result = subprocess.run(
        [bun, "scripts/emit-audio-registry-keys.ts"],
        cwd=_MOBILE_DIR,
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def _dry_run(rows: list[dict], pack: Path, cwd: Path) -> list[dict]:
    cwd.mkdir(exist_ok=True)
    keys = [row["id"] for row in rows]
    result = subprocess.run(
        [sys.executable, "-S", str(_GENERATOR_PATH), "--dry-run", "--keys", *keys],
        cwd=cwd,
        env={"GAME_PACK_DIR": str(pack), "HOME": str(cwd)},
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode == 0, result.stderr
    return [json.loads(line) for line in result.stdout.splitlines()]


def test_registry_sources_equal_delivered_files() -> None:
    registry = _registry_sources()
    textures = set(registry["texture"].values())
    families = {
        ".": set(registry["sound"].values()) - textures,
        "music": set(registry["music"].values()),
        "soundscapes": set(registry["soundscape"].values()),
        "textures": textures,
    }
    for subdir, played in families.items():
        roots = (_SOUNDS_DIR,) if subdir == "soundscapes" else (_SOUNDS_DIR, pack_file("").parent / "media/sounds")
        bundled = {str(path) for root in roots for path in (root / subdir).glob("*.mp3")}
        assert bundled, f"{subdir}: missing bundled files"
        assert played == bundled, subdir


def test_shipped_remote_loops_have_authored_beds() -> None:
    manifest = json.loads(pack_file("audio_manifest.json").read_text())
    by_id = {row["id"]: row for row in manifest}
    for bed, loops in {
        "rural_town_uneasy": (
            "harbor_activity",
            "harbor_quiet",
            "market_bustle",
            "temple_row_chanting",
            "town_night",
            "village_night",
        ),
        "guild_hall_bustle": ("forge_hammering", "tavern_busy", "training_hall_practice"),
        "wind_ruins": (
            "dungeon_ancient_hum",
            "dungeon_resonance_deep",
            "forest_night",
            "hollow_wrongness",
            "still_meadow",
        ),
    }.items():
        assert by_id[bed]["delivery"] == "bundled"
        for loop in loops:
            assert (by_id[loop]["delivery"], by_id[loop].get("bed")) == ("remote", bed), loop
    for row in manifest:
        if row["kind"] == "music":
            assert row["delivery"] == ("bundled" if row["id"] == "title" else "remote"), row["id"]


def test_every_manifest_row_has_a_cli_recipe(tmp_path: Path) -> None:
    manifest = pack_file("audio_manifest.json")
    rows = json.loads(manifest.read_text())
    assert rows
    actual = _dry_run(rows, manifest.parent.parent, tmp_path)
    assert actual == [{"id": row["id"], **row["generation"]} for row in rows]


def test_dry_run_uses_the_edited_pack_recipe(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    rows = json.loads(pack_file("audio_manifest.json").read_text())
    row = rows[0]
    recipe = row["generation"]
    recipe.update(
        prompt=f"Scratch recipe for {row['id']}",
        engine="stable-audio-3-small-music",
        duration=row["duration_ms"] / 1000 + 0.25,
        settings={"steps": 12, "cfg_scale": 1.5},
        seed=42,
        recorded=False,
    )
    content = scratch_pack(tmp_path, monkeypatch, copy=False)
    (content / "audio_manifest.json").write_text(json.dumps(rows))
    assert _dry_run([row], content.parent, tmp_path / "run") == [{"id": row["id"], **recipe}]
