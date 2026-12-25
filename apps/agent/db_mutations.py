"""Database write/mutation operations. All async, accept optional conn parameter."""

import json
import logging
import uuid
from datetime import datetime
from typing import TYPE_CHECKING

import asyncpg

import db
from db_activity_queries import activity_data as validate_activity_data
from player_projections import stamp_player_projections
from release_pin import latest_content_release
from session_versions import SessionVersions

if TYPE_CHECKING:
    from combat_state import CombatState

logger = logging.getLogger("divineruin.db")


async def add_player_known_recipe(
    player_id: str,
    recipe_id: str,
    learned_via: str,
    *,
    conn: asyncpg.Connection | asyncpg.Pool | None = None,
) -> bool:
    """Record that a player learned a recipe. Returns True if a new row was
    inserted, False if the player already knew it (PK conflict) — lets
    _learn_recipe_impl distinguish a fresh learn from a no-op re-learn."""
    _conn = conn or await db.get_pool()
    inserted = await _conn.fetchval(
        """
        INSERT INTO player_known_recipes (player_id, recipe_id, learned_via)
        VALUES ($1, $2, $3)
        ON CONFLICT (player_id, recipe_id) DO NOTHING
        RETURNING recipe_id
        """,
        player_id,
        recipe_id,
        learned_via,
    )
    return inserted is not None


async def update_player_hp(
    player_id: str,
    current_hp: int,
    *,
    temp_hp: int | None = None,
    conn: asyncpg.Connection | asyncpg.Pool | None = None,
) -> None:
    _conn = conn or await db.get_pool()
    hp = "jsonb_set(data, '{hp,current}', $2::jsonb)"
    if temp_hp is None:
        await _conn.execute(f"UPDATE players SET data = {hp} WHERE player_id = $1", player_id, json.dumps(current_hp))
    else:
        await _conn.execute(
            f"UPDATE players SET data = jsonb_set({hp}, '{{temp_hp}}', $3::jsonb) WHERE player_id = $1",
            player_id,
            json.dumps(current_hp),
            json.dumps(temp_hp),
        )


async def update_player_temp_hp(player_id: str, temporary: int, *, conn: asyncpg.Connection) -> None:
    await conn.execute(
        "UPDATE players SET data = jsonb_set(data, '{temp_hp}', $2::jsonb) WHERE player_id = $1",
        player_id,
        json.dumps(temporary),
    )


async def update_player_location(
    player_id: str, location_id: str, *, conn: asyncpg.Connection | asyncpg.Pool | None = None
) -> None:
    _conn = conn or await db.get_pool()
    await _conn.execute(
        """
        UPDATE players
        SET data = jsonb_set(data, '{location_id}', $2::jsonb)
        WHERE player_id = $1
        """,
        player_id,
        json.dumps(location_id),
    )


async def update_player_xp(player_id: str, new_xp: int, new_level: int, *, conn: asyncpg.Connection) -> None:
    await conn.execute(
        """
        UPDATE players
        SET data = jsonb_set(jsonb_set(data, '{xp}', $2::jsonb), '{level}', $3::jsonb)
        WHERE player_id = $1
        """,
        player_id,
        json.dumps(new_xp),
        json.dumps(new_level),
    )
    await stamp_player_projections(player_id, conn=conn)


async def increment_crafting_skill_counter(
    player_id: str, *, conn: asyncpg.Connection | asyncpg.Pool | None = None
) -> None:
    """Atomically +1 the player's hidden Crafting skill counter (story-006).

    Single UPSERT — no read-compute-write — so concurrent crafting Failures can't
    lose an increment. Spec failure consolation reward, game_mechanics_crafting.md:106.
    """
    _conn = conn or await db.get_pool()
    await _conn.execute(
        """
        INSERT INTO player_crafting_skill_counter (player_id, counter, updated_at)
        VALUES ($1, 1, NOW())
        ON CONFLICT (player_id)
        DO UPDATE SET counter = player_crafting_skill_counter.counter + 1, updated_at = NOW()
        """,
        player_id,
    )


def quantity_delta_expr(data_col: str, delta_param: str) -> str:
    """Build the jsonb_set SQL expression that adds a signed integer delta to a
    player_inventory row's quantity field (a missing quantity defaults to 0).

    The single source of the signed quantity-delta write, shared by add_inventory_item
    (the ON CONFLICT increment, where the existing row is `player_inventory.data`) and
    db_mutations_inventory.transact_inventory (the signed UPDATE, where it is `data`).

    `data_col` and `delta_param` are caller-supplied SQL identifiers/placeholders
    (e.g. "data", "player_inventory.data", "$3") — never user input — so the f-string
    interpolation is injection-safe (same static-fragment pattern as
    ability_persistence.update_player_resources)."""
    return (
        f"jsonb_set({data_col}, '{{quantity}}', "
        f"(COALESCE(({data_col}->>'quantity')::int, 0) + {delta_param})::text::jsonb)"
    )


async def add_inventory_item(
    player_id: str,
    item_id: str,
    quantity: int,
    *,
    tainted: bool,
    stolen_from: str | None = None,
    conn: asyncpg.Connection | asyncpg.Pool | None = None,
) -> None:
    _conn = conn or await db.get_pool()
    await _conn.execute(
        f"""
        INSERT INTO player_inventory (player_id, item_id, data, tainted, stolen_from)
        VALUES ($1, $2, $3::jsonb, $5, $6)
        ON CONFLICT (player_id, item_id, tainted, stolen_from)
        DO UPDATE SET data = {quantity_delta_expr("player_inventory.data", "$4")}
        """,
        player_id,
        item_id,
        json.dumps({"quantity": quantity, "equipped": False}),
        quantity,
        tainted,
        stolen_from,
    )


async def remove_inventory_item(
    player_id: str,
    item_id: str,
    *,
    tainted: bool = False,
    stolen_from: str | None = None,
    conn: asyncpg.Connection | asyncpg.Pool | None = None,
) -> bool:
    _conn = conn or await db.get_pool()
    result = await _conn.execute(
        "DELETE FROM player_inventory WHERE player_id = $1 AND item_id = $2 AND tainted = $3 "
        "AND stolen_from IS NOT DISTINCT FROM $4",
        player_id,
        item_id,
        tainted,
        stolen_from,
    )
    return result == "DELETE 1"


async def set_player_quest(
    player_id: str, quest_id: str, data: dict, *, conn: asyncpg.Connection | asyncpg.Pool | None = None
) -> None:
    _conn = conn or await db.get_pool()
    await _conn.execute(
        """
        INSERT INTO player_quests (player_id, quest_id, data)
        VALUES ($1, $2, $3::jsonb)
        ON CONFLICT (player_id, quest_id)
        DO UPDATE SET data = $3::jsonb
        """,
        player_id,
        quest_id,
        json.dumps(data),
    )


async def set_npc_disposition(
    npc_id: str,
    player_id: str,
    disposition: str,
    reason: str,
    *,
    conn: asyncpg.Connection | asyncpg.Pool | None = None,
) -> None:
    _conn = conn or await db.get_pool()
    data = json.dumps({"disposition": disposition, "reason": reason})
    await _conn.execute(
        """
        INSERT INTO npc_dispositions (npc_id, player_id, data)
        VALUES ($1, $2, $3::jsonb)
        ON CONFLICT (npc_id, player_id)
        DO UPDATE SET data = $3::jsonb
        """,
        npc_id,
        player_id,
        data,
    )


async def save_combat_state(
    combat_id: str, data: dict, *, conn: asyncpg.Connection | asyncpg.Pool | None = None
) -> None:
    _conn = conn or await db.get_pool()
    await _conn.execute(
        """
        INSERT INTO combat_instances (combat_id, data)
        VALUES ($1, $2::jsonb)
        ON CONFLICT (combat_id) DO UPDATE SET data = $2::jsonb
        """,
        combat_id,
        json.dumps(data),
    )


async def load_combat_state(
    combat_id: str, *, conn: asyncpg.Connection | asyncpg.Pool | None = None, for_update: bool = False
) -> "CombatState | None":
    """Decode a combat row's JSONB and migrate its snapshot, or return None if absent.

    Pass the caller's active transaction connection when requesting a row lock.
    """
    from combat_state import load_snapshot

    _conn = conn or await db.get_pool()
    query = "SELECT data FROM combat_instances WHERE combat_id = $1"
    if for_update:
        query += " FOR UPDATE"
    row = await _conn.fetchrow(query, combat_id)
    if row is None:
        return None
    raw = row["data"]
    data = json.loads(raw) if isinstance(raw, str) else raw
    return load_snapshot(data)


async def delete_combat_state(combat_id: str, *, conn: asyncpg.Connection | asyncpg.Pool | None = None) -> None:
    _conn = conn or await db.get_pool()
    await _conn.execute("DELETE FROM combat_instances WHERE combat_id = $1", combat_id)


async def log_world_event(
    event_type: str, data: dict, *, conn: asyncpg.Connection | asyncpg.Pool | None = None, at: datetime | None = None
) -> None:
    _conn = conn or await db.get_pool()
    await _conn.execute(
        "INSERT INTO world_events_log (event_id, data, timestamp) VALUES ($1, $2::jsonb, COALESCE($3::timestamptz, NOW()))",
        event_type,
        json.dumps(data),
        at,
    )


# --- Map progress ---


async def upsert_map_progress(
    player_id: str,
    location_id: str,
    connections: list[str],
    *,
    conn: asyncpg.Connection | asyncpg.Pool | None = None,
) -> None:
    """Record first arrival, or mark a later stay without replacing discovered connections."""
    _conn = conn or await db.get_pool()
    await _conn.execute(
        """
        INSERT INTO player_map_progress (player_id, location_id, data)
        VALUES ($1, $2, $3::jsonb)
        ON CONFLICT (player_id, location_id) DO UPDATE
        SET data = EXCLUDED.data || player_map_progress.data || '{"revisited": true}'::jsonb
        """,
        player_id,
        location_id,
        json.dumps({"connections": connections}),
    )


async def record_departure(
    player_id: str,
    location_id: str,
    *,
    conn: asyncpg.Connection | asyncpg.Pool | None = None,
) -> None:
    """Mark a location as visited when the player leaves it, keeping any existing row.

    Character creation writes no map row for the starting location, so without this a return to the
    start would read as a first stay. The row carries no connections (the departed location's exits
    are not in hand); the next arrival's upsert fills them in.
    """
    _conn = conn or await db.get_pool()
    await _conn.execute(
        """
        INSERT INTO player_map_progress (player_id, location_id, data)
        VALUES ($1, $2, '{}'::jsonb)
        ON CONFLICT (player_id, location_id) DO NOTHING
        """,
        player_id,
        location_id,
    )


# --- Player flags ---


async def set_player_flag(
    player_id: str,
    flag: str,
    value: bool | str | int | dict,
    *,
    conn: asyncpg.Connection | asyncpg.Pool | None = None,
) -> None:
    _conn = conn or await db.get_pool()
    # Ensure 'flags' key exists, then set the specific flag
    await _conn.execute(
        """
        UPDATE players
        SET data = jsonb_set(
            CASE WHEN data ? 'flags' THEN data
                 ELSE jsonb_set(data, '{flags}', '{}'::jsonb)
            END,
            ARRAY['flags', $2],
            $3::jsonb
        )
        WHERE player_id = $1
        """,
        player_id,
        flag,
        json.dumps(value),
    )


# --- Session lifecycle ---


async def save_session_summary(
    player_id: str,
    session_id: str,
    summary_data: dict,
    *,
    versions: SessionVersions,
    conn: asyncpg.Connection | asyncpg.Pool | None = None,
) -> None:
    """Save the recap and end release while preserving the original session stamp."""
    _conn = conn or await db.get_pool()
    end_release_id = await latest_content_release(_conn)
    await _conn.execute(
        """
        INSERT INTO session_summaries
            (player_id, session_id, data, content_release_id, content_release_end_id, code_version)
        VALUES ($1, $2, $3::jsonb, $4, $5, $6)
        ON CONFLICT (player_id, session_id) DO UPDATE
        SET data = EXCLUDED.data, content_release_end_id = EXCLUDED.content_release_end_id
        """,
        player_id,
        session_id,
        json.dumps(summary_data),
        versions.content_release_id,
        end_release_id,
        versions.code_version,
    )


async def create_async_activity(
    player_id: str, activity_data: dict, *, conn: asyncpg.Connection | asyncpg.Pool | None = None
) -> str:
    """Create a new async activity. Returns the activity ID.

    Pass the claim transaction connection when the activity consumes a slot."""
    activity_id = f"activity_{uuid.uuid4().hex[:12]}"
    validate_activity_data(activity_id, activity_data)
    _conn = conn or await db.get_pool()
    await _conn.execute(
        "INSERT INTO async_activities (id, player_id, data) VALUES ($1, $2, $3::jsonb)",
        activity_id,
        player_id,
        json.dumps(activity_data),
    )
    return activity_id


async def create_workspace_rental(
    player_id: str,
    location_id: str,
    workspace_type: str,
    source: str,
    expires_at: datetime | None,
    *,
    conn: asyncpg.Connection | asyncpg.Pool | None = None,
) -> str:
    """Create a workspace_rentals row (the rental write path). Returns the rental id.

    `source` is the acquisition track ('rental'/'standing'/'portable'); `expires_at`
    is a datetime (timed rental) or None (standing/permanent access)."""
    _conn = conn or await db.get_pool()
    rental_id = f"rent_{uuid.uuid4().hex[:12]}"
    await _conn.execute(
        """
        INSERT INTO workspace_rentals (id, player_id, location_id, workspace_type, source, expires_at)
        VALUES ($1, $2, $3, $4, $5, $6)
        """,
        rental_id,
        player_id,
        location_id,
        workspace_type,
        source,
        expires_at,
    )
    return rental_id


async def consume_player_materials(
    player_id: str,
    allocation: dict[str, int],
    *,
    allow_tainted: bool = False,
    conn: asyncpg.Connection | asyncpg.Pool | None = None,
) -> None:
    """Consume validated recipe units inside the caller's transaction."""
    connection = conn or await db.get_pool()
    raw = await connection.fetchval(
        "SELECT consume_materials($1, $2::jsonb, $3)", player_id, json.dumps(allocation), allow_tainted
    )
    if raw is not None:
        item_id = json.loads(raw)["item_id"]
        raise ValueError(f"consume_player_materials: allocation exceeds held quantity for {item_id}")


async def update_activity(
    activity_id: str, updates: dict, *, conn: asyncpg.Connection | asyncpg.Pool | None = None
) -> None:
    """Update specific fields in an activity's JSONB data."""
    _conn = conn or await db.get_pool()
    await _conn.execute(
        "UPDATE async_activities SET data = data || $2::jsonb WHERE id = $1",
        activity_id,
        json.dumps(updates),
    )


async def create_player(
    player_id: str, account_id: str | None, data: dict, *, conn: asyncpg.Connection | None = None
) -> dict:
    """INSERT or update player. If a row already exists (e.g. from auth), update its data."""
    if conn is None:
        async with db.transaction() as transaction:
            return await create_player(player_id, account_id, data, conn=transaction)
    await conn.execute(
        "INSERT INTO players (player_id, account_id, data) VALUES ($1, $2, $3::jsonb) "
        "ON CONFLICT (player_id) DO UPDATE SET data = EXCLUDED.data, updated_at = NOW()",
        player_id,
        account_id,
        json.dumps(data),
    )
    return await stamp_player_projections(player_id, conn=conn)


async def update_player_portrait(
    player_id: str, portrait_url: str, *, conn: asyncpg.Connection | asyncpg.Pool | None = None
) -> None:
    """Store portrait_url in the player's JSONB data."""
    _conn = conn or await db.get_pool()
    await _conn.execute(
        """
        UPDATE players
        SET data = jsonb_set(data, '{portrait_url}', $2::jsonb)
        WHERE player_id = $1
        """,
        player_id,
        json.dumps(portrait_url),
    )
