import logging
from types import MappingProxyType
from typing import TYPE_CHECKING

from combat_sound_content import COMBAT_SOUND_IDS, bundled_sound_assets

if TYPE_CHECKING:
    from session_data import SessionData

logger = logging.getLogger("divineruin.action_sound_content")


CATALOG_TABLE = "action_sounds"


def parse_action_sounds(rows: object, combat_ids: set[str], base_ids: set[str], assets: set[str]) -> dict[str, str]:
    if not isinstance(rows, list) or not rows:
        raise ValueError("action sound content must be a nonempty list")
    exports: dict[str, str] = {}
    ids: set[str] = set()
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("action sound rows must be objects")
        export, sound_id, asset = (row.get(field) for field in ("export", "id", "asset"))
        if (
            not isinstance(export, str)
            or not export
            or not isinstance(sound_id, str)
            or not sound_id
            or not isinstance(asset, str)
            or not asset
        ):
            raise ValueError("action sound export, id, and asset must be nonempty strings")
        if export in exports or sound_id in ids or sound_id in base_ids or sound_id in combat_ids:
            raise ValueError(f"duplicate action sound row: {export}/{sound_id}")
        if asset not in assets:
            raise ValueError(f"unmapped action sound asset: {asset}")
        exports[export] = sound_id
        ids.add(sound_id)
    return exports


_exports: dict[str, str] = {}
ACTION_SOUND_EXPORTS = MappingProxyType(_exports)
ACTION_SOUND_IDS: set[str] = set()


def is_loaded() -> bool:
    return bool(ACTION_SOUND_EXPORTS)


def install_action_sounds(rows: object, base_ids: set[str], assets: set[str]) -> None:
    exports = parse_action_sounds(rows, COMBAT_SOUND_IDS, base_ids, assets)
    _exports.clear()
    _exports.update(exports)
    ACTION_SOUND_IDS.clear()
    ACTION_SOUND_IDS.update(exports.values())


async def load_action_sounds() -> None:
    from db import fetch_catalog

    rows = await fetch_catalog("SELECT id, data FROM action_sounds")
    install_action_sounds(list(rows.values()), *bundled_sound_assets())


async def publish_action_sound(session: "SessionData", sound_id: str) -> None:
    import event_types as E
    from game_events import publish_game_event

    if not is_loaded():
        raise RuntimeError("action_sounds catalog is not loaded")
    if sound_id not in ACTION_SOUND_IDS:
        raise ValueError(f"unknown action sound: {sound_id}")
    try:
        await publish_game_event(session.room, E.PLAY_SOUND, {"sound_name": sound_id}, event_bus=session.event_bus)
    except Exception:
        logger.exception("Failed to publish action sound %s", sound_id)
