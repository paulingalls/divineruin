"""Lock and validate player rows within a caller-owned transaction."""

from collections.abc import Sequence

from livekit.agents.llm import ToolError


async def lock_players(player_ids: Sequence[str], *, queries, conn) -> dict[str, dict]:
    players = await queries.get_players_for_update(list(player_ids), conn=conn)
    for player_id in player_ids:
        if player_id not in players:
            raise ToolError(f"Player '{player_id}' is no longer available.")
    return players
