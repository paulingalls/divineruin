"""Database reads for player, location, and skill state."""

import json
import logging
from datetime import datetime

import asyncpg

import aethos_clock
import db
from aethos_clock import aethos_day
from catalog_parse import parse_str
from db_inventory_snapshot import get_inventory_item as get_inventory_item
from db_inventory_snapshot import get_inventory_snapshot as get_inventory_snapshot
from db_inventory_snapshot import get_player_inventory as get_player_inventory
from db_quest_queries import get_unstarted_quests_by_giver as get_unstarted_quests_by_giver
from inventory_allocation import consumable_stacks as consumable_stacks
from inventory_allocation import first_consumable_stack as first_consumable_stack
from market_phase import MarketEntry, Occurrence
from market_prices import regional_market
from npc_moves import MOVES_AT_INSTANT
from npc_presence import NPCPresence, PresenceHold, npcs_at_location, project_refused_companion, read_npc_presence
from region_types import REGION_CITY

logger = logging.getLogger("divineruin.db")


async def _hydrate_skill_tiers(players: dict[str, dict], conn: asyncpg.Connection | asyncpg.Pool) -> None:
    if not players:
        return
    for player in players.values():
        player.pop("skill_tiers", None)
    # `untrained` is the tier column's DEFAULT, so mark_narrative_moment's tier-less INSERT leaves a
    # row that claims no tier. Hydrating it would shadow _get_skill_tier's proficiency fallback and
    # read a proficient character back as untrained; dropping it is lossless, because untrained IS
    # that fallback's floor.
    rows = await conn.fetch(
        "SELECT player_id, skill_id, tier FROM skill_advancement WHERE player_id = ANY($1) AND tier <> 'untrained'",
        list(players),
    )
    for row in rows:
        players[row["player_id"]].setdefault("skill_tiers", {})[row["skill_id"]] = row["tier"]


async def get_player(
    player_id: str,
    *,
    conn: asyncpg.Connection | asyncpg.Pool | None = None,
    for_update: bool = False,
) -> dict | None:
    _conn = conn or await db.get_pool()
    sql = "SELECT data FROM players WHERE player_id = $1"
    if for_update:
        sql += " FOR UPDATE"
    row = await _conn.fetchrow(sql, player_id)
    return None if row is None else await _player_data(player_id, row["data"], _conn)


async def get_player_at_patron_revision(
    player_id: str, *, conn: asyncpg.Connection | asyncpg.Pool | None = None
) -> tuple[dict | None, int]:
    """One read of a player's data and its committed ``patron_revision`` column, which stays out of the data."""
    _conn = conn or await db.get_pool()
    row = await _conn.fetchrow("SELECT data, patron_revision FROM players WHERE player_id = $1", player_id)
    data = None if row is None else await _player_data(player_id, row["data"], _conn)
    return data, 0 if row is None else row["patron_revision"]


async def _player_data(player_id: str, raw: str, _conn: asyncpg.Connection | asyncpg.Pool) -> dict | None:
    data = json.loads(raw)
    # Guard against double-encoded JSONB (stored as JSON string instead of object)
    if isinstance(data, str):
        logger.warning("Double-encoded player data for %s -- run data migration", player_id)
        data = json.loads(data)
    if not isinstance(data, dict):
        logger.warning("Player %s has non-dict data: %s", player_id, type(data).__name__)
        return None
    await _hydrate_skill_tiers({player_id: data}, _conn)
    return data


async def get_players_for_update(
    player_ids: list[str], *, conn: asyncpg.Connection | asyncpg.Pool | None = None
) -> dict[str, dict]:
    """Batch id-ordered ``FOR UPDATE`` fetch for multiple players. Returns ``{player_id: data}``.

    ``ORDER BY player_id`` is the deterministic lock order for a multi-target batch (M4.8 story-007's
    OOC condition party-gate batch fetch, replacing N per-target ``get_player`` round-trips; feeds
    story-008's caster-then-targets lock ordering). Mirrors ``get_npc_dispositions``' ``= ANY($1)``
    batch shape and reuses ``get_player``'s double-encoded-JSONB guard. An id with no ``players`` row
    is simply absent from the returned map — callers fail loud on a requested id missing from it.
    """
    if not player_ids:
        return {}
    _conn = conn or await db.get_pool()
    rows = await _conn.fetch(
        "SELECT player_id, data FROM players WHERE player_id = ANY($1) ORDER BY player_id FOR UPDATE",
        player_ids,
    )
    result: dict[str, dict] = {}
    for row in rows:
        data = json.loads(row["data"])
        if isinstance(data, str):
            logger.warning("Double-encoded player data for %s -- run data migration", row["player_id"])
            data = json.loads(data)
        if not isinstance(data, dict):
            logger.warning("Player %s has non-dict data: %s", row["player_id"], type(data).__name__)
            continue
        result[row["player_id"]] = data
    await _hydrate_skill_tiers(result, _conn)
    return result


async def get_market_occurrences(region: str, *, conn: asyncpg.Connection | None = None) -> tuple[Occurrence, ...]:
    reader = conn if conn is not None else await db.get_pool()
    rows = await reader.fetch(
        """
        SELECT event_id, region_id, start_day, active_days, recovery_days, data
        FROM public.market_events WHERE region_id = $1
        ORDER BY event_id, start_day
        """,
        region,
    )
    return tuple(Occurrence.from_row(row) for row in rows)


async def get_settlement_market(location: dict | None, instant: datetime) -> list[MarketEntry]:
    if location is None or location.get("region_type") != REGION_CITY:
        return []
    region = parse_str(location.get("region"), f"location {location['id']}.region")
    return regional_market(await get_market_occurrences(region), aethos_day(instant))


async def get_npc_presence(location_id: str, *, instant: datetime, hold: PresenceHold | None = None) -> NPCPresence:
    return await read_npc_presence(location_id, await db.get_pool(), instant=instant, hold=hold)


async def get_npcs_at_location(
    location_id: str,
    *,
    player_id: str | None = None,
    conn: asyncpg.Connection | asyncpg.Pool | None = None,
    instant: datetime | None = None,
) -> list[dict]:
    connection = conn or await db.get_pool()
    present = await npcs_at_location(location_id, connection, instant=instant)
    if player_id is None:
        return present
    player = await get_player(player_id, conn=connection)
    if player is None:
        raise RuntimeError(f"Scoped NPC presence requested for missing player {player_id!r}")
    return project_refused_companion(present, player, location_id)


async def get_targets_at_location(
    location_id: str, *, conn: asyncpg.Connection | asyncpg.Pool | None = None
) -> list[dict]:
    _conn = conn or await db.get_pool()
    rows = await _conn.fetch(
        f"""
        WITH moves AS ({MOVES_AT_INSTANT}),
        targets AS (
            SELECT state.npc_id, state.data,
                CASE WHEN moves.npc_id IS NULL THEN state.data->>'location' ELSE moves.visible_location END AS location
            FROM npc_state state LEFT JOIN moves ON moves.npc_id = state.npc_id
            WHERE NOT EXISTS (SELECT 1 FROM npcs npc WHERE npc.id = state.npc_id AND npc.data ? 'retired')
        )
        SELECT npc_id, data, location FROM targets WHERE location = $1
        """,
        location_id,
        aethos_clock.now(),
    )
    return [{"npc_id": row["npc_id"], **json.loads(row["data"]), "location": row["location"]} for row in rows]


async def get_skill_advancement(
    player_id: str, *, conn: asyncpg.Connection | asyncpg.Pool | None = None
) -> dict[str, dict]:
    """Fetch all skill advancement data for a player.

    Returns dict keyed by skill_id: {"tier": str, "use_counter": int, "narrative_moment_ready": bool}
    """
    _conn = conn or await db.get_pool()
    rows = await _conn.fetch(
        "SELECT skill_id, tier, use_counter, narrative_moment_ready FROM skill_advancement WHERE player_id = $1",
        player_id,
    )
    return {
        row["skill_id"]: {
            "tier": row["tier"],
            "use_counter": row["use_counter"],
            "narrative_moment_ready": row["narrative_moment_ready"],
        }
        for row in rows
    }


async def get_single_skill_advancement(
    player_id: str,
    skill: str,
    *,
    conn: asyncpg.Connection | asyncpg.Pool | None = None,
    default_tier: str = "untrained",
) -> dict:
    """Fetch one skill's advancement counters with the earned starting tier.

    The column default ``untrained`` also represents a tier-less narrative-moment row. In that
    case the caller's proficiency-derived default remains authoritative, matching player hydration.
    """
    _conn = conn or await db.get_pool()
    row = await _conn.fetchrow(
        "SELECT tier, use_counter, narrative_moment_ready FROM skill_advancement WHERE player_id = $1 AND skill_id = $2",
        player_id,
        skill,
    )
    if row is None:
        return {"tier": default_tier, "use_counter": 0, "narrative_moment_ready": False}
    return {
        "tier": default_tier if row["tier"] == "untrained" else row["tier"],
        "use_counter": row["use_counter"],
        "narrative_moment_ready": row["narrative_moment_ready"],
    }
