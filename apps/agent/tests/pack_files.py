"""Locate authored fixtures through the scripts project's pack resolver."""

import importlib.util
import shutil
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    "game_pack", Path(__file__).resolve().parents[3] / "scripts/game_pack.py"
)
assert _spec is not None and _spec.loader is not None
_pack = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_pack)
FIXTURE_PACK = Path(__file__).resolve().parents[3] / "games/fixture"


def pack_file(filename: str) -> Path:
    return _pack.pack_file(filename)


def scratch_pack(tmp_path: Path, monkeypatch, *, copy: bool = True) -> Path:
    """Select a scratch pack under tmp_path and return its content directory.

    With copy, the scratch pack starts as a copy of the currently selected pack.
    """
    source = pack_file("")
    monkeypatch.setenv("GAME_PACK_DIR", str(tmp_path))
    content = pack_file("")
    if copy:
        shutil.copytree(source, content)
    else:
        content.mkdir(parents=True)
    return content
