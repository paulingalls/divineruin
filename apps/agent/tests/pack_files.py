"""Locate authored fixtures through the scripts project's pack resolver."""

import importlib.util
import json
import shutil
from pathlib import Path
from types import ModuleType

ROOT = Path(__file__).resolve().parents[3]


def _script(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, ROOT / f"scripts/{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_pack = _script("game_pack")
selection = _script("pack_selection")
FIXTURE_PACK = ROOT / selection.FIXTURE


def pack_file(filename: str) -> Path:
    return _pack.pack_file(filename)


def selected_combat_world(fixture_id: str, shipped_id: str) -> str:
    return fixture_id if pack_file("").parent == FIXTURE_PACK else shipped_id


def town_location() -> str:
    return selected_combat_world("fixture_quay", "accord_guild_hall")


def wilds_location() -> str:
    return selected_combat_world("fixture_wood", "greyvale_wilderness_north")


def party_companion() -> str:
    return selected_combat_world("fixture_rook", "companion_kael")


def inn_location() -> str:
    return selected_combat_world("fixture_inn", "millhaven_inn")


def gnasher_encounter() -> str:
    return selected_combat_world("fixture_gnasher_stream", "hollow_gnasher_pack")


def scratch_pack(tmp_path: Path, monkeypatch, *, copy: bool = True) -> Path:
    """Select a scratch pack under tmp_path and return its content directory.

    With copy, the scratch pack starts as a copy of the currently selected pack.
    """
    source = pack_file("")
    monkeypatch.setenv("GAME_PACK_DIR", str(tmp_path))
    content = pack_file("")
    if copy:
        shutil.copytree(source, content)
        shutil.copytree(source.parent / "media", content.parent / "media")
    else:
        content.mkdir(parents=True)
    return content


def edit_plain_words(content: Path, *added: str, remove: tuple[str, ...] = ()) -> None:
    path = content / "prompt_world.json"
    world = json.loads(path.read_text())
    original = set(world["plain_words"])
    world["plain_words"] = sorted((original | set(added)) - set(remove))
    path.write_text(json.dumps(world))
