from pathlib import Path
from types import MappingProxyType

CATALOG_TABLE = "combat_sounds"


_ROOT = Path(__file__).resolve().parents[2]


def bundled_sound_assets(root: Path = _ROOT) -> tuple[set[str], set[str]]:
    directory = root / "apps/mobile/assets/sounds"
    base = {path.stem for path in directory.glob("*.mp3") if path.is_file()}
    return base, base | {path.stem for path in (directory / "textures").glob("*.mp3") if path.is_file()}


def parse_combat_sounds(rows: object, assets: set[str]) -> dict[str, str]:
    if not isinstance(rows, list) or not rows:
        raise ValueError("combat sound content must be a nonempty list")
    exports: dict[str, str] = {}
    ids = set()
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("combat sound rows must be objects")
        export, sound_id, asset = (row.get(field) for field in ("export", "id", "asset"))
        if (
            not isinstance(export, str)
            or not export
            or not isinstance(sound_id, str)
            or not sound_id
            or not isinstance(asset, str)
            or not asset
        ):
            raise ValueError("combat sound export, id, and asset must be nonempty strings")
        if export in exports or sound_id in ids:
            raise ValueError(f"duplicate combat sound row: {export}/{sound_id}")
        if asset not in assets:
            raise ValueError(f"unmapped combat sound asset: {asset}")
        exports[export] = sound_id
        ids.add(sound_id)
    return exports


_exports: dict[str, str] = {}
COMBAT_SOUND_EXPORTS = MappingProxyType(_exports)
COMBAT_SOUND_IDS: set[str] = set()


def is_loaded() -> bool:
    return bool(COMBAT_SOUND_EXPORTS)


def install_combat_sounds(rows: object, assets: set[str]) -> None:
    exports = parse_combat_sounds(rows, assets)
    _exports.clear()
    _exports.update(exports)
    COMBAT_SOUND_IDS.clear()
    COMBAT_SOUND_IDS.update(exports.values())


async def load_combat_sounds() -> None:
    from db import fetch_catalog

    rows = await fetch_catalog("SELECT id, data FROM combat_sounds")
    install_combat_sounds(list(rows.values()), bundled_sound_assets()[1])
