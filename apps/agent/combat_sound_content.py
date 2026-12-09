from collections.abc import Iterator
from pathlib import Path
from types import MappingProxyType

from world_schema import validate_world_row

_ROOT = Path(__file__).resolve().parents[2]


def bundled_sound_assets(root: Path | None = None) -> tuple[set[str], set[str]]:
    directory = (root or _ROOT) / "apps/mobile/assets/sounds"
    base = {path.stem for path in directory.glob("*.mp3") if path.is_file()}
    return base, base | {path.stem for path in (directory / "textures").glob("*.mp3") if path.is_file()}


def parse_combat_sounds(rows: object, base: set[str], assets: set[str]) -> dict[str, str]:
    exports: dict[str, str] = {}
    ids: set[str] = set()
    for row in admitted_sound_rows("combat_sounds", rows):
        export, sound_id, asset = row["export"], row["id"], row["asset"]
        if export in exports or sound_id in ids or (sound_id in base and asset != sound_id):
            raise ValueError(f"duplicate combat sound row: {export}/{sound_id}")
        if asset not in assets:
            raise ValueError(f"unmapped combat sound asset: {asset}")
        exports[export] = sound_id
        ids.add(sound_id)
    return exports


def admitted_sound_rows(catalog: str, rows: object) -> Iterator[dict]:
    if isinstance(rows, dict) and rows:
        candidates = rows.items()
    elif isinstance(rows, list) and rows:
        candidates = (
            (row.get("id", f"<row {index}>") if isinstance(row, dict) else f"<row {index}>", row)
            for index, row in enumerate(rows)
        )
    else:
        raise ValueError(f"{catalog} content must be a nonempty catalog")
    for identity, row in candidates:
        validate_world_row(catalog, f"{catalog}.json", str(identity), row)
        yield row


_exports: dict[str, str] = {}
COMBAT_SOUND_EXPORTS = MappingProxyType(_exports)
COMBAT_SOUND_IDS: set[str] = set()


def is_loaded() -> bool:
    return bool(COMBAT_SOUND_EXPORTS)


def install_combat_sounds(exports: dict[str, str]) -> None:
    _exports.clear()
    _exports.update(exports)
    COMBAT_SOUND_IDS.clear()
    COMBAT_SOUND_IDS.update(exports.values())
