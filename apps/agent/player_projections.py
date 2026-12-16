"""Persist gameplay projections alongside the player data that determines them."""

import json

import asyncpg

from companion_profiles import select_companion_for_archetype
from patron_favor import get_patron_tier
from patron_passives import effective_max_hp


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
        companion = player.get("companion", {})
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
