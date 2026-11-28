"""NPCs — DB-loaded content catalog (Phase 6 / M6.1, story-004).

content/npcs.json is the single source of truth for authored world NPCs. This module
is the in-memory catalog that narration and other SYNCHRONOUS consumers read at
build time, mirroring role_archetypes.py: a module-global dict populated by
load_npcs() at startup (or set_npcs() in tests), a fail-loud parse_npc_row shared by
the DB loader and the JSON test fixture, and sync accessors.

It complements the async db_content_queries.get_npc() (Valkey+Postgres, used by tool
handlers that already await): same source rows, different timing/shape. NPC records
are static content, so the catalog is loaded once and never invalidated.

Generic field validation comes from the shared catalog_parse module — the npcs.json row
IS the contract. default_disposition is validated against the canonical 5-tier ladder (the
shared role_archetypes.DISPOSITIONS SSOT), and role_archetype is required: story-004 binds
every NPC to a catalog archetype.
"""

import json
import logging

from catalog_parse import parse_dict, parse_str, parse_str_list
from role_archetypes import DISPOSITIONS
from social_resolution import RESISTANCE_TAGS
from traveling_merchant import parse_itinerary

logger = logging.getLogger("divineruin.npcs")

_npcs: dict[str, dict] = {}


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
    if not isinstance(lines, dict) or lines.keys() != {"fought", "fled", "withdrew"}:
        raise ValueError(f"{npc_id}.lost_scout_reports must have fought, fled and withdrew responses")
    responses = {outcome: parse_str(line, f"{npc_id}.lost_scout_reports.{outcome}") for outcome, line in lines.items()}
    if any(not line.strip() for line in responses.values()):
        raise ValueError(f"{npc_id}.lost_scout_reports has a blank response")
    return responses


def parse_npc_row(npc_id: str, data: dict) -> dict:
    """Validate a raw NPC dict (JSON file or DB JSONB) fail-loud; return it unchanged.

    Shared by load_npcs (DB) and the JSON test fixture. Consumers read the row by key
    (npc["name"], npc["personality"], npc["knowledge"]), so the validated dict is
    returned as-is rather than wrapped in a dataclass. Wraps the underlying error with
    the row id for context.
    """
    try:
        parse_str(data["name"], f"{npc_id}.name")
        parse_str(data["role"], f"{npc_id}.role")
        parse_str(data["role_archetype"], f"{npc_id}.role_archetype")
        parse_str(data["speech_style"], f"{npc_id}.speech_style")
        parse_str(data["voice_id"], f"{npc_id}.voice_id")
        if "portrait" in data:
            parse_str(data["portrait"], f"{npc_id}.portrait")
        parse_str(data["faction"], f"{npc_id}.faction")
        parse_str_list(data["personality"], f"{npc_id}.personality")
        parse_dict(data["knowledge"], f"{npc_id}.knowledge")
        if "lost_scout_reports" in data:
            lost_scout_report_lines(npc_id, data)
        parse_itinerary(npc_id, data)
        parse_dict(data["schedule"], f"{npc_id}.schedule")
        disposition = parse_str(data["default_disposition"], f"{npc_id}.default_disposition")
        if disposition not in DISPOSITIONS:
            raise ValueError(f"{npc_id}.default_disposition {disposition!r} not in {DISPOSITIONS}")
        # resistance_tags is optional (defaults to none); when present, every tag must be a
        # canonical personality tag so it actually gates a Tier-3 argument in the social
        # resolver instead of silently no-opping. Fail loud, mirroring default_disposition.
        resistance_tags = data.get("resistance_tags", [])
        parse_str_list(resistance_tags, f"{npc_id}.resistance_tags")
        for tag in resistance_tags:
            if tag not in RESISTANCE_TAGS:
                raise ValueError(f"{npc_id}.resistance_tags {tag!r} not in {RESISTANCE_TAGS}")
        return data
    except (KeyError, TypeError) as e:
        raise ValueError(f"Malformed npcs row {npc_id!r}: {e}") from e


def set_npcs(config: dict[str, dict]) -> None:
    """Test seam: populate _npcs directly without going through the DB."""
    _validate_unique_voice_ids(config)
    _npcs.clear()
    _npcs.update(config)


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
    loaded: dict[str, dict] = {}
    for row in rows:
        data = json.loads(row["data"]) if isinstance(row["data"], str) else row["data"]
        loaded[row["id"]] = parse_npc_row(row["id"], data)
    _validate_unique_voice_ids(loaded)
    _npcs.clear()
    _npcs.update(loaded)
    logger.info("Loaded %d NPCs", len(_npcs))
