"""Resolve the configured game pack independently of the working directory."""

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def game_pack_dir() -> Path:
    return (ROOT / (os.environ.get("GAME_PACK_DIR") or "games/divineruin")).resolve()


def pack_file(filename: str) -> Path:
    return game_pack_dir() / "content" / filename


def pack_input(filename: str) -> str:
    """Name a tracked pack input relative to Proof's checkout."""
    return pack_file(filename).relative_to(ROOT).as_posix()
