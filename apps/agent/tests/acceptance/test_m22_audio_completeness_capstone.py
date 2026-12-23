"""Every bundled sound has a real mobile source and a regeneration prompt."""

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


def test_registry_sources_equal_bundled_files() -> None:
    registry = _registry_sources()
    textures = set(registry["texture"].values())
    families = {
        ".": set(registry["sound"].values()) - textures,
        "music": set(registry["music"].values()),
        "soundscapes": set(registry["soundscape"].values()),
        "textures": textures,
    }
    for subdir, played in families.items():
        bundled = {str(path) for path in (_SOUNDS_DIR / subdir).glob("*.mp3")}
        assert bundled, f"{subdir}: missing bundled files"
        assert played == bundled, subdir


def test_every_manifest_row_has_a_cli_recipe(tmp_path: Path) -> None:
    manifest = pack_file("audio_manifest.json")
    rows = json.loads(manifest.read_text())
    assert rows
    actual = _dry_run(rows, manifest.parent.parent, tmp_path)
    assert actual == [{"id": row["id"], **row["generation"]} for row in rows]


def test_dry_run_uses_the_edited_pack_recipe(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    rows = json.loads(pack_file("audio_manifest.json").read_text())
    row = next(row for row in rows if row["status"] == "bundled")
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
