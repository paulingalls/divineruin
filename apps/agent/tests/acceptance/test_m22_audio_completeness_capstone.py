"""Every bundled sound has a real mobile source and a regeneration prompt."""

from __future__ import annotations

import functools
import importlib.util
import json
import shutil
import subprocess
from pathlib import Path

import pytest

# tests/acceptance/<this file> -> parents[3] is the repo's apps/ dir.
_APPS_DIR = Path(__file__).resolve().parents[3]
_REPO_ROOT = _APPS_DIR.parents[0]
_SOUNDS_DIR = _APPS_DIR / "mobile" / "assets" / "sounds"
_MOBILE_DIR = _APPS_DIR / "mobile"
_GENERATOR_PATH = _REPO_ROOT / "scripts" / "audio" / "generate_spell_sfx.py"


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


@functools.cache
def _load_prompts() -> dict[str, str]:
    """Import the generator PROMPTS SSOT by file path (it lives outside the agent package)."""
    spec = importlib.util.spec_from_file_location("generate_spell_sfx", _GENERATOR_PATH)
    assert spec and spec.loader, f"cannot load generator at {_GENERATOR_PATH}"
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.PROMPTS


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


def test_every_bundled_stem_is_generatable() -> None:
    prompts = _load_prompts()
    bundled = {p.stem for p in _SOUNDS_DIR.glob("**/*.mp3")}
    ungeneratable = sorted(bundled - set(prompts))
    assert not ungeneratable, f"bundled stems with no PROMPT regenerate recipe (not generatable): {ungeneratable}"
