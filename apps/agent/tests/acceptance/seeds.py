"""Seeding helpers for Postgres-backed acceptance tests.

Content tables (locations, training_programs, ...) are seeded wholesale by
scripts/seed_content.py::seed; these helpers add the per-test player and
training rows that the scenarios drive against.
"""

from __future__ import annotations

import json
from decimal import Decimal

import asyncpg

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


async def seed_player(
    conn: asyncpg.Connection | asyncpg.Pool,
    *,
    player_id: str = "player_1",
    class_: str = "skirmisher",
    location_id: str = "accord_guild_hall",
    known_spells: tuple[str, ...] = (),
) -> str:
    """Upsert a player row with a valid archetype and starting location.

    `class_` picks the companion too: every companion surface derives the assigned
    companion from the archetype's `complements` (companion_profiles.select_companion_for_archetype),
    so a scenario about Kael must seed a class Kael complements.
    `known_spells` seeds the castable spell library (seed_known_spells).
    """
    data = {**_DEFAULT_PLAYER, "class": class_, "location_id": location_id}
    await conn.execute(
        """
        INSERT INTO players (player_id, data) VALUES ($1, $2::jsonb)
        ON CONFLICT (player_id) DO UPDATE SET data = $2::jsonb
        """,
        player_id,
        json.dumps(data),
    )
    await seed_known_spells(conn, player_id, known_spells)
    return player_id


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


async def seed_mentor_training_gates(
    conn: asyncpg.Connection | asyncpg.Pool,
    player_id: str,
    mentor_id: str,
    *,
    disposition: str = "friendly",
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


async def seed_async_activity(
    conn: asyncpg.Connection | asyncpg.Pool,
    *,
    activity_id: str,
    player_id: str = "player_1",
    errand_type: str = "scout",
    destination: str = "millhaven",
    status: str = "in_progress",
    resolve_at: str | None = None,
) -> str:
    """Insert a companion_errand async_activities row, mirroring the dispatch tool's
    data shape (errand_tools._dispatch_companion_errand_impl) field-for-field so the
    async worker treats it identically to a tool-dispatched errand."""
    data = {
        "status": status,
        "activity_type": "companion_errand",
        "start_time": "2026-01-01T00:00:00+00:00",
        "duration_min_seconds": 14400,
        "duration_max_seconds": 28800,
        "resolve_at": resolve_at or "2026-01-01T01:00:00+00:00",
        "parameters": {"errand_type": errand_type, "destination": destination},
        "outcome": None,
        "narration_text": None,
        "narration_audio_url": None,
        "decision_options": None,
    }
    await conn.execute(
        """
        INSERT INTO async_activities (id, player_id, data) VALUES ($1, $2, $3::jsonb)
        ON CONFLICT (id) DO UPDATE SET data = $3::jsonb
        """,
        activity_id,
        player_id,
        json.dumps(data),
    )
    return activity_id


async def seed_training_activity(
    conn: asyncpg.Connection | asyncpg.Pool,
    *,
    activity_id: str,
    player_id: str = "player_1",
    activity_type: str = "technique_base",
    state: str = "running_first_half",
    data: dict | None = None,
) -> str:
    """Insert a training_activities row in a given state (for resolve / slot-conflict
    scenarios that need a pre-existing cycle)."""
    payload = data if data is not None else {"program_id": "combat_basics", "program_name": "Combat Fundamentals"}
    await conn.execute(
        """
        INSERT INTO training_activities (id, player_id, activity_type, state, data)
        VALUES ($1, $2, $3, $4, $5::jsonb)
        ON CONFLICT (id) DO UPDATE SET state = $4, data = $5::jsonb
        """,
        activity_id,
        player_id,
        activity_type,
        state,
        json.dumps(payload),
    )
    return activity_id
