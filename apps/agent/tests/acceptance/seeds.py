"""Seeding helpers for Postgres-backed acceptance tests.

Content tables (locations, training_programs, ...) are seeded wholesale by
scripts/seed_content.py::seed; these helpers add the per-test player and
training rows that the scenarios drive against.
"""

from __future__ import annotations

import json
from datetime import datetime
from decimal import Decimal

import asyncpg
from pack_files import selected_combat_world, town_location

import db
import db_queries
import progression_tools
from world_schema import validate_world_row


async def _set_race(pool, player_id: str, race: str) -> None:
    """Set players.data race the cast path reads (seed_player_with_pools leaves it unset)."""
    await pool.execute(
        "UPDATE players SET data = jsonb_set(data, '{race}', $2::jsonb) WHERE player_id = $1",
        player_id,
        json.dumps(race),
    )


_DEFAULT_PLAYER = {
    "name": "Acceptance Tester",
    "speed": 30,
    "level": 2,
    "xp": 0,
    "gold": 0,
    "equipment": {},
    "backstory": "",
    "inventory": [],
    "attributes": {
        "strength": 12,
        "dexterity": 16,
        "constitution": 14,
        "intelligence": 10,
        "wisdom": 13,
        "charisma": 8,
    },
    "proficiencies": ["stealth", "perception"],
    "saving_throw_proficiencies": ["strength", "dexterity"],
    "hp": {"current": 28, "max": 28},
    "ac": 15,
}


def neutral_attributes(**overrides: int) -> dict[str, int]:
    return dict.fromkeys(_DEFAULT_PLAYER["attributes"], 10) | overrides


def player_seed_data(class_: str, location_id: str, **overrides: object) -> dict:
    return {**_DEFAULT_PLAYER, "class": class_, "location_id": location_id, **overrides}


async def seed_player(
    conn: asyncpg.Connection | asyncpg.Pool,
    *,
    player_id: str = "player_1",
    class_: str = "skirmisher",
    location_id: str = "accord_guild_hall",
    known_spells: tuple[str, ...] = (),
) -> str:
    """Upsert a player row with a valid archetype and starting location.

    `known_spells` seeds the castable spell library (seed_known_spells).
    """
    from db_transactions import write_transaction
    from player_projections import stamp_player_projections

    async with write_transaction(conn) as tx:
        data = player_seed_data(class_, location_id)
        await tx.execute(
            """
            INSERT INTO players (player_id, data) VALUES ($1, $2::jsonb)
            ON CONFLICT (player_id) DO UPDATE SET data = $2::jsonb
            """,
            player_id,
            json.dumps(data),
        )
        await stamp_player_projections(player_id, conn=tx)
        await seed_known_spells(tx, player_id, known_spells)
    return player_id


async def award_xp(
    pid: str, amount: int, reason: str
) -> tuple[progression_tools.AwardXpResult, list[tuple[str, dict]]]:
    """Drive the production XP Resolve on a locked row and return its buffered events."""
    pending_events: list[tuple[str, dict]] = []
    async with db.transaction() as conn:
        player = await db_queries.get_player(pid, conn=conn, for_update=True)
        assert player is not None
        result = await progression_tools._award_xp_core(
            player_id=pid,
            player=player,
            amount=amount,
            source="fixture",
            reason=reason,
            conn=conn,
            pending_events=pending_events,
        )
    return result, pending_events


def location_row(location_id: str, *, x: int, y: int, **fields: object) -> dict:
    """A schema-valid ad hoc location row at a map position no authored location uses.

    Authored map positions stay below x=900; ad hoc rows take x >= 990 with a distinct y each.
    `fields` override the defaults (region, terrain, name, ...)."""
    row: dict = {
        "id": location_id,
        "name": "Wilds",
        "tier": 1,
        "district": "wilds",
        "region": "off_catalog",
        "region_type": "wilderness",
        "terrain": "forest",
        "tags": [],
        "atmosphere": "Quiet trees.",
        "exits": {},
        "corruption_level": 0,
        **fields,
    }
    row["map_position"] = {"x": x, "y": y, "label": row["name"], "region": row["region"]}
    validate_world_row("location", "locations.json", location_id, row)
    return row


OFF_CATALOG_WILDS = location_row("off_catalog_wilds", x=990, y=0)


async def seed_off_catalog_wilds(conn: asyncpg.Connection | asyncpg.Pool) -> str:
    """Insert the terrain-only `off_catalog_wilds` location: no settlement and no authored region,
    so a resurrection anchor resolved from it falls through to the tier-3/tier-4 fallbacks."""
    await conn.execute(
        "INSERT INTO locations (id, data) VALUES ($1, $2::jsonb) ON CONFLICT (id) DO NOTHING",
        OFF_CATALOG_WILDS["id"],
        json.dumps(OFF_CATALOG_WILDS),
    )
    return OFF_CATALOG_WILDS["id"]


async def seed_gold(conn: asyncpg.Connection | asyncpg.Pool, player_id: str, gold: Decimal | int | float) -> None:
    result = await conn.execute(
        "UPDATE players SET data = jsonb_set(data, '{gold}', to_jsonb($2::numeric)) WHERE player_id = $1",
        player_id,
        Decimal(str(gold)),
    )
    assert result == "UPDATE 1", f"Missing fixture player {player_id}"


async def seed_known_spells(
    conn: asyncpg.Connection | asyncpg.Pool, player_id: str, spell_ids: tuple[str, ...]
) -> None:
    """Add unprepared discovery rows to the character's castable spell library."""
    for spell_id in spell_ids:
        await conn.execute(
            "INSERT INTO character_spells (player_id, spell_id, acquisition_track, is_prepared) "
            "VALUES ($1, $2, 'discovery', FALSE) ON CONFLICT (player_id, spell_id) DO NOTHING",
            player_id,
            spell_id,
        )


async def seed_player_with_pools(
    conn: asyncpg.Connection | asyncpg.Pool,
    *,
    player_id: str = "player_1",
    class_: str = "skirmisher",
    location_id: str = "accord_guild_hall",
    stamina_current: int = 10,
    focus_current: int = 10,
    equipped_electives: tuple[str, ...] = (),
    known_spells: tuple[str, ...] = (),
) -> str:
    """seed_player + add the Stamina/Focus pools the ability-activation tool reads.

    seed_player's default has no pools; jsonb_set on the top-level '{stamina}' /
    '{focus}' keys (parent `data` exists) initializes them. Shared by the M2.2 and
    M9 ability/variant capstones, which deduct real Stamina/Focus on activation.

    Pass `equipped_electives` to give the character ownership of L4/L8 elective
    techniques (a character_abilities row each) — the own-the-base gate (story-006)
    rejects activating/training a variant of an elective with no row.
    """
    await seed_player(conn, player_id=player_id, class_=class_, location_id=location_id, known_spells=known_spells)
    await conn.execute(
        "UPDATE players SET data = jsonb_set(jsonb_set(data, '{stamina}', $2::jsonb), '{focus}', $3::jsonb) "
        "WHERE player_id = $1",
        player_id,
        json.dumps({"current": stamina_current, "max": 10}),
        json.dumps({"current": focus_current, "max": 10}),
    )
    for ability_id in equipped_electives:
        await conn.execute(
            """
            INSERT INTO character_abilities (player_id, ability_id, equipped)
            VALUES ($1, $2, TRUE)
            ON CONFLICT (player_id, ability_id) DO NOTHING
            """,
            player_id,
            ability_id,
        )
    return player_id


async def seed_warrior_owning_base(
    conn: asyncpg.Connection | asyncpg.Pool,
    player_id: str,
    base_ability_id: str,
    *,
    location_id: str = "accord_guild_hall",
) -> None:
    """Seed a warrior with Stamina/Focus pools who already owns ``base_ability_id``.

    The own-the-base gate (story-006) requires a character_abilities row for the base
    elective before a variant of it can be trained or activated by its variant id — so the
    warrior must own the base, not just have the pools. Shared by the M9 and M6.3
    mentor-variant capstones, which all train/activate a variant of an owned base.
    """
    await seed_player_with_pools(
        conn, player_id=player_id, class_="warrior", location_id=location_id, equipped_electives=(base_ability_id,)
    )
    await conn.execute(
        "UPDATE players SET data = jsonb_set(data, '{level}', '4'::jsonb) WHERE player_id = $1",
        player_id,
    )


async def insert_standing(
    conn: asyncpg.Connection | asyncpg.Pool, npc_id: str, player_id: str, standing: str, at: datetime
) -> None:
    # An update would reset the timestamp because of the table's update trigger.
    await conn.execute(
        "INSERT INTO npc_dispositions (npc_id, player_id, data, updated_at) VALUES ($1, $2, $3, $4)",
        npc_id,
        player_id,
        json.dumps({"disposition": standing}),
        at,
    )


async def seed_mentor_training_gates(
    conn: asyncpg.Connection | asyncpg.Pool,
    player_id: str,
    mentor_id: str,
    *,
    disposition: str = "friendly",
    standing_at: datetime | None = None,
    gold: int = 50,
    skill: tuple[str, str] | None = ("athletics", "trained"),
) -> None:
    """Seed a player's M6.3 mentor training-requirement gates for ``mentor_id``.

    Co-location is supplied separately via the ctx location_id (a mentor schedule stage);
    this seeds the disposition / gold / skill requirements a ``mentor{}`` block can demand,
    so a capstone can drive learn(variant) past check_mentor_requirements. Shared by the M9
    train->unlock->activate capstone and the M6.3 gating capstone. Pass ``skill=None`` for a
    mentor with no skill gate.
    """
    await conn.execute(
        "UPDATE players SET data = jsonb_set(data, '{gold}', $2::jsonb) WHERE player_id = $1",
        player_id,
        json.dumps(gold),
    )
    if standing_at is not None:
        await insert_standing(conn, mentor_id, player_id, disposition, standing_at)
    else:
        await conn.execute(
            "INSERT INTO npc_dispositions (npc_id, player_id, data) VALUES ($1, $2, $3::jsonb) "
            "ON CONFLICT (npc_id, player_id) DO UPDATE SET data = $3::jsonb",
            mentor_id,
            player_id,
            json.dumps({"disposition": disposition}),
        )
    if skill is not None:
        skill_id, tier = skill
        await conn.execute(
            "INSERT INTO skill_advancement (player_id, skill_id, tier, use_counter, narrative_moment_ready) "
            "VALUES ($1, $2, $3, 0, FALSE) "
            "ON CONFLICT (player_id, skill_id) DO UPDATE SET tier = $3",
            player_id,
            skill_id,
            tier,
        )


async def clear_training_activities(conn: asyncpg.Connection | asyncpg.Pool, player_id: str = "player_1") -> None:
    """Drop any training rows so each scenario starts from an empty slot."""
    await conn.execute("DELETE FROM training_activities WHERE player_id = $1", player_id)


async def clear_async_activities(conn: asyncpg.Connection | asyncpg.Pool, player_id: str = "player_1") -> None:
    """Drop any async_activities (crafting/companion_errand) so the companion slot starts empty."""
    await conn.execute("DELETE FROM async_activities WHERE player_id = $1", player_id)


async def dispatch_due_errand(
    conn: asyncpg.Connection | asyncpg.Pool,
    player_id: str,
    resolve_at: str,
    *,
    location_id: str | None = None,
    destination: str | None = None,
) -> str:
    """Dispatch through the registered voice tool before advancing its timer."""
    from _kismet_fate_fixtures import game_tools
    from sample_fixtures import make_context

    from companion_profiles import load_companion_profiles
    from companion_refusal import assigned_companion_id
    from db_mutations import set_player_flag
    from db_queries import get_player
    from dispatch_agent import DispatchAgent

    await set_player_flag(player_id, "companion_met", True, conn=conn)
    await load_companion_profiles()
    player = await get_player(player_id, conn=conn)
    assert player is not None
    companion = assigned_companion_id(player)
    assert companion is not None
    if location_id is None:
        location_id = town_location()
    if destination is None:
        destination = selected_combat_world("fixture_outer_quay", "millhaven")
    session = make_context(player_id, location_id=location_id).userdata
    call = game_tools(session, agent=DispatchAgent())
    with session._bind_authenticated_actor(player_id, 1, lambda *_: None):
        result = await call(
            "begin_activity",
            activity={
                "kind": "companion_errand",
                "companion_id": companion,
                "errand_type": "scout",
                "destination": destination,
            },
        )
    activity_id = result["activity_id"]
    await conn.execute(
        "UPDATE async_activities SET data=jsonb_set(data, '{resolve_at}', to_jsonb($2::text)) WHERE id=$1",
        activity_id,
        resolve_at,
    )
    return activity_id
