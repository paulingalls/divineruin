"""Read held-event side effects at the same quest boundaries as the live walks."""

import json

import db_queries

_FLAGS = ("greyvale_corruption", "faction_alert", "faction_interest", "millhaven_siege")
_NPCS = ("veythar_archivist_theron", "syrath_operative_nyx", "kindra_guildmaster_dara")


async def snapshot(arc):
    player = await db_queries.get_player(arc.player)
    assert player is not None
    flags = player.get("flags", {})
    locations = await arc.pool.fetch(
        """SELECT npc_id, data->>'location' AS location FROM npc_state WHERE npc_id = ANY($1)
           UNION ALL SELECT npc_id, location_id FROM npc_moves WHERE npc_id = ANY($1)
           ORDER BY npc_id, location""",
        list(_NPCS),
    )
    return {flag: flags.get(flag) for flag in _FLAGS}, locations


async def assert_quiet(arc, response, before, *ids):
    occurrences = await arc.pool.fetch(
        "SELECT event_id FROM event_occurrences WHERE event_id = ANY($1) AND player_id=$2",
        list(ids),
        arc.player,
    )
    rows = await arc.pool.fetch("SELECT data FROM events WHERE id = ANY($1)", list(ids))
    assert len(rows) == len(ids)
    descriptions = {json.loads(row["data"])["description"] for row in rows}
    receipt = [cue["description"] for cue in response.get("authored_events", {}).get("cues", [])]
    speech = [entry.instructions for entry in arc.bg._speech_queue]
    leaked = {description for description in descriptions if any(description in line for line in receipt + speech)}
    assert (await snapshot(arc), occurrences, leaked) == (before, [], set())
