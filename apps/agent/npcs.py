"""DB-loaded catalog of authored world NPCs."""

import json
import logging
from collections.abc import Collection
from typing import cast

from aethos_clock import world_clock
from role_archetypes import DISPOSITIONS
from social_resolution import RESISTANCE_TAGS
from traveling_merchant import itinerary_from_validated_npc
from world_effect_targets import disposition_aliases
from world_schema import validate_world_row

logger = logging.getLogger("divineruin.npcs")

_npcs: dict[str, dict] = {}
_aliases: dict[str, str] = {}


def _validate_unique_voice_ids(config: dict[str, dict]) -> None:
    owners: dict[str, str] = {}
    for npc_id, npc in config.items():
        voice_id = npc["voice_id"]
        previous = owners.get(voice_id)
        if previous is not None:
            raise ValueError(f"duplicate voice_id {voice_id!r} on NPCs {previous!r} and {npc_id!r}")
        owners[voice_id] = npc_id


def lost_scout_report_lines(npc_id: str, npc: dict) -> dict[str, str]:
    lines = npc.get("lost_scout_reports")
    validate_world_row("npc", "npcs.json", npc_id, lines, definition="lostScoutReports", prefix=("lost_scout_reports",))
    return cast(dict[str, str], lines)


def parse_npc_row(npc_id: str, data: dict, *, day_start_hour: int) -> dict:
    validate_world_row("npc", "npcs.json", npc_id, data)
    if "itinerary" in data:
        itinerary_from_validated_npc(npc_id, data, day_start_hour=day_start_hour)
    disposition = data["default_disposition"]
    if disposition not in DISPOSITIONS:
        raise ValueError(f"{npc_id}.default_disposition {disposition!r} not in {DISPOSITIONS}")
    for tag in data.get("resistance_tags", ()):
        if tag not in RESISTANCE_TAGS:
            raise ValueError(f"{npc_id}.resistance_tags {tag!r} not in {RESISTANCE_TAGS}")
    return data


def _npc_aliases(config: dict[str, dict], companion_ids: Collection[str]) -> dict[str, str]:
    _validate_unique_voice_ids(config)
    return disposition_aliases(config, companion_ids)


def admit_npcs(
    rows: dict[str, dict], companion_ids: Collection[str], *, day_start_hour: int
) -> tuple[dict[str, dict], dict[str, str]]:
    config = {npc_id: parse_npc_row(npc_id, data, day_start_hour=day_start_hour) for npc_id, data in rows.items()}
    return config, _npc_aliases(config, companion_ids)


def set_npcs(config: dict[str, dict], *, companion_ids: tuple[str, ...] = ()) -> None:
    _install_npcs(config, _npc_aliases(config, companion_ids))


def _install_npcs(config: dict[str, dict], aliases: dict[str, str]) -> None:
    global _aliases
    _npcs.clear()
    _npcs.update(config)
    _aliases = aliases


def disposition_npc_id(target: str) -> str:
    return _aliases.get(target, target)


def get_npc_sync(npc_id: str) -> dict | None:
    """Return the authored NPC record for an id, or None if unknown. Synchronous."""
    return _npcs.get(npc_id)


def is_loaded() -> bool:
    """True once the catalog has been populated (startup load or test seam)."""
    return bool(_npcs)


def all_npcs() -> list[dict]:
    """Return a snapshot of the loaded NPC catalog."""
    if not _npcs:
        raise RuntimeError("NPC catalog is not loaded")
    return list(_npcs.values())


async def load_npcs() -> None:
    """Load the NPC catalog from the DB into _npcs.

    Called at agent + async-worker startup beside load_role_archetypes(). Fails loud if
    the query or a row errors. Builds a local dict then swaps in one synchronous step
    (no await between), so a malformed row fails loud WITHOUT wiping an already-loaded
    map and a concurrent get_npc_sync never observes a half-populated map.
    """
    import db

    pool = await db.get_pool()
    rows = await pool.fetch("SELECT id, data FROM npcs")
    config: dict[str, dict] = {}
    for row in rows:
        data = json.loads(row["data"]) if isinstance(row["data"], str) else row["data"]
        config[row["id"]] = data
    companion_rows = await pool.fetch("SELECT id FROM companions")
    _install_npcs(
        *admit_npcs(config, tuple(row["id"] for row in companion_rows), day_start_hour=world_clock().day_start_hour)
    )
    logger.info("Loaded %d NPCs", len(_npcs))
