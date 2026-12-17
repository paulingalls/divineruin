"""Persist gameplay projections alongside the player data that determines them."""

import json

import asyncpg

from archetypes import parse_archetype_row
from companion_profiles import select_companion_for_archetype
from leveling import SPELL_TIERS, is_spell_tier_unlocked
from patron_favor import get_patron_tier
from patron_passives import effective_max_hp
from spell_knowledge import admitted_spell_sources


async def stamp_player_projections(player_id: str, *, conn: asyncpg.Connection) -> dict:
    """Read and stamp the post-write row within the caller's transaction."""
    raw = await conn.fetchval("SELECT data FROM players WHERE player_id = $1 FOR UPDATE", player_id)
    if raw is None:
        raise ValueError(f"missing player row: {player_id}")
    player = json.loads(raw)
    projections = {}
    favor = player.get("divine_favor")
    if favor is not None:
        favor["tier"] = get_patron_tier(favor)
        projections["divine_favor"] = favor
    hp = player.get("hp")
    if hp is not None and "max" in hp:
        hp["effective_max"] = effective_max_hp(player, hp["max"])
        projections["hp"] = hp
    if archetype := player.get("class"):
        raw_chassis = await conn.fetchval("SELECT data FROM archetypes WHERE id = $1", archetype)
        if raw_chassis is None:
            raise ValueError(f"Player {player_id} has unknown archetype {archetype!r}")
        chassis = parse_archetype_row(archetype, json.loads(raw_chassis))
        tiers = None
        if chassis.magic_source is not None:
            level = player.get("level")
            if type(level) is not int:
                raise ValueError(f"Player {player_id} requires an integer level to stamp unlocked_spell_tiers")
            tiers = sorted(tier for tier in SPELL_TIERS if is_spell_tier_unlocked(chassis, tier, level))
        projections["unlocked_spell_tiers"] = tiers
        projections["admitted_spell_sources"] = (
            None if chassis.magic_source is None else admitted_spell_sources(chassis.magic_source)
        )

        companion = player.get("companion", {})
        # The assignment becomes player state. Catalog changes need a migration to reassign existing players.
        if companion.get("assigned_id") is None:
            rows = await conn.fetch("SELECT id, data FROM companions")
            complements = {row["id"]: json.loads(row["data"])["complements"] for row in rows}
            projections["companion"] = {
                **companion,
                "assigned_id": select_companion_for_archetype(archetype, complements=complements),
            }
    if projections:
        await conn.execute(
            "UPDATE players SET data = data || $2::jsonb "
            "WHERE player_id = $1 AND data IS DISTINCT FROM data || $2::jsonb",
            player_id,
            json.dumps(projections),
        )
    return player | projections
