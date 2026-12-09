"""Locate authored fixtures through the scripts project's pack resolver."""

import importlib.util
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    "game_pack", Path(__file__).resolve().parents[3] / "scripts/game_pack.py"
)
assert _spec is not None and _spec.loader is not None
_pack = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_pack)


def pack_file(filename: str) -> Path:
    return _pack.pack_file(filename)
