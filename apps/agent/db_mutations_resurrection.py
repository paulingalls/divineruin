"""DB persistence for M4.4 resurrection (story-003).

Its own module (db_mutations.py is over the 500-line cap), same shape as db_mutations_death /
db_mutations_conditions. Writes the cost + revive state on players.data JSONB:
- attributes.<attr>  — permanent attribute penalty (delta, accumulates)
- maxhp_override      — negative int, the death-7+ -1/level fraying (delta, accumulates)
- hp.current + location_id — the revive (HP + anchor placement)
- last_rested_settlement_id — anchor tier-3 state

All accept conn= for transaction participation, mirroring the sibling mutation modules.
"""

import json
from collections.abc import Mapping
from dataclasses import dataclass

import asyncpg

import db
import play_events
from catalog_parse import ATTRIBUTE_KEYS
from db_transactions import write_transaction
from encounter_state_registry import resurrection_flag_prefixes
from player_projections import stamp_player_projections

# Gate the dynamic jsonb path so a bad key can't be written. Canonical six (catalog_parse SSOT).
_VALID_ATTRS = frozenset(ATTRIBUTE_KEYS)


async def apply_attribute_penalty(
    player_id: str,
    attribute: str,
    delta: int,
    *,
    conn: asyncpg.Connection | asyncpg.Pool | None = None,
) -> None:
    """Add ``delta`` (negative for a penalty) to players.data.attributes.<attribute>, in SQL so the
    read-modify-write is one atomic statement. Fails loud on an unrecognized attribute."""
    if attribute not in _VALID_ATTRS:
        raise ValueError(f"unknown attribute: {attribute!r}")
    _conn = conn or await db.get_pool()
    await _conn.execute(
        "UPDATE players SET data = jsonb_set(data, ARRAY['attributes', $2], "
        "to_jsonb(COALESCE((data #>> ARRAY['attributes', $2])::int, 10) + $3)) "
        "WHERE player_id = $1",
        player_id,
        attribute,
        delta,
    )


async def apply_maxhp_override_delta(
    player_id: str,
    delta: int,
    *,
    conn: asyncpg.Connection | asyncpg.Pool | None = None,
) -> None:
    """Add ``delta`` to players.data.maxhp_override (negative; accumulates across death-7+ deaths)."""
    async with write_transaction(conn or await db.get_pool()) as connection:
        await connection.execute(
            "UPDATE players SET data = jsonb_set(data, '{maxhp_override}', "
            "to_jsonb(COALESCE((data->>'maxhp_override')::int, 0) + $2)) WHERE player_id = $1",
            player_id,
            delta,
        )
        await stamp_player_projections(player_id, conn=connection)


async def revive_player(
    player_id: str,
    location_id: str,
    hp_current: int,
    *,
    conn: asyncpg.Connection | asyncpg.Pool | None = None,
) -> None:
    """Place the returning character and clear encounter flags on resurrection. ``hp_current`` is the
    caller's already-clamped value (trigger_character_death clamps to the post-override effective max)."""
    async with write_transaction(conn or await db.get_pool(), join_existing=True) as connection:
        old_location = await play_events.lock_location(connection, player_id)
        await connection.execute(
            """UPDATE players SET data = jsonb_set(
                   jsonb_set(jsonb_set(data, '{location_id}', $2::jsonb), '{hp,current}', $3::jsonb),
                   '{flags}', CASE WHEN jsonb_typeof(data->'flags') = 'object' THEN (data->'flags') - ARRAY(
                       SELECT flag FROM jsonb_object_keys(data->'flags') AS flag
                       WHERE EXISTS (SELECT FROM unnest($4::text[]) AS prefix WHERE starts_with(flag, prefix))
                   ) ELSE COALESCE(data->'flags', '{}'::jsonb) END, false)
               WHERE player_id = $1""",
            player_id,
            json.dumps(location_id),
            json.dumps(hp_current),
            resurrection_flag_prefixes(),
        )
        await play_events.location(connection, player_id, old_location, location_id)


async def set_hollow_killed(
    player_id: str,
    *,
    conn: asyncpg.Connection | asyncpg.Pool | None = None,
) -> None:
    """Mark the character as Hollow-killed (M4.4 story-007): died under a Hollowed condition, so a
    divine_revivify cast on the corpse is refused. Sets players.data.hollow_killed = true (1-level
    jsonb_set, same discipline as the sibling writers). Permanent — never cleared."""
    _conn = conn or await db.get_pool()
    await _conn.execute(
        "UPDATE players SET data = jsonb_set(data, '{hollow_killed}', 'true'::jsonb) WHERE player_id = $1",
        player_id,
    )


async def read_hollow_killed(
    player_id: str,
    *,
    conn: asyncpg.Connection | asyncpg.Pool | None = None,
) -> bool:
    """Whether the character is Hollow-killed (M4.4 story-007). Defaults False when the row/key is
    absent or null — the Revivify gate treats a missing mark as not-Hollow-killed."""
    _conn = conn or await db.get_pool()
    row = await _conn.fetchrow(
        "SELECT (data->>'hollow_killed')::bool AS hollow_killed FROM players WHERE player_id = $1",
        player_id,
    )
    if row is None:
        return False
    return bool(row["hollow_killed"])


async def set_last_rested_settlement(
    player_id: str,
    location_id: str,
    *,
    conn: asyncpg.Connection | asyncpg.Pool | None = None,
) -> None:
    """Record the player's last-rested settlement (anchor tier-3). Called on a long rest in a
    settlement (rest_mechanics); the resolver reads it when no same-region settlement exists."""
    _conn = conn or await db.get_pool()
    await _conn.execute(
        "UPDATE players SET data = jsonb_set(data, '{last_rested_settlement_id}', $2::jsonb) WHERE player_id = $1",
        player_id,
        json.dumps(location_id),
    )


async def read_last_rested_settlement(
    player_id: str,
    *,
    conn: asyncpg.Connection | asyncpg.Pool | None = None,
) -> str | None:
    """Return the player's last-rested settlement id, or None when unset/absent."""
    _conn = conn or await db.get_pool()
    row = await _conn.fetchrow(
        "SELECT data->>'last_rested_settlement_id' AS last_rested_settlement_id FROM players WHERE player_id = $1",
        player_id,
    )
    if row is None:
        return None
    return row["last_rested_settlement_id"]


@dataclass(frozen=True)
class DeathFight:
    combat_id: str
    encounter_id: str | None
    levels: Mapping[str, int]


async def record_play_death(
    conn: asyncpg.Connection,
    player_id: str,
    location_id: str | None,
    level: int,
    cost_waived: bool,
    fight: DeathFight | None,
) -> None:
    await play_events.append(
        conn,
        player_id,
        "death",
        {
            "location_id": location_id,
            # A primary who joined mid-fight has no participant level.
            "level": fight.levels.get(player_id, level) if fight else level,
            "cost_waived": cost_waived,
            "encounter_id": fight.encounter_id if fight else None,
            "combat_id": fight.combat_id if fight else None,
        },
    )
