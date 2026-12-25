"""Async tool preconditions — Stage/DB-backed guards that raise ToolError.

Distinct from tool_support.py (pure functions, no IO): these read the
authoritative Stage at call time to gate an Act before it mutates. ADR 0007 —
"the Stage gates applicability" — realized as a Resolve-level precondition, not a
per-agent tool list. M7 collapse exposes the former city-superset verbs in every
region; this is where a settlement-flavoured verb confirms its Stage affordance.
"""

from livekit.agents.llm import ToolError

import aethos_clock
import db_content_queries
import db_queries
from npc_presence import describe_whereabouts, npc_presence_facts, whereabouts_text


async def require_npc_present(
    location_id: str, npc_id: str, *, queries=db_queries, content=db_content_queries, suffix: str = ""
) -> None:
    """Raise ToolError unless ``npc_id`` is present at ``location_id``.

    Presence uses the NPC whereabouts at the current Aethos instant.
    Reads the authoritative Stage, never an agent's cached region. ``suffix`` tailors
    the refusal to the calling verb (e.g. " to repair your gear"); ``queries`` is a
    seam for the roster read and ``content`` supplies whereabouts on refusal.
    """
    instant = aethos_clock.now()
    present = await queries.get_npcs_at_location(location_id, instant=instant)
    if npc_id not in {npc["id"] for npc in present}:
        refusal = f"{npc_id} isn't here{suffix}."
        if (npc := await content.get_npc(npc_id)) is not None:
            move = await content.get_npc_move(npc_id, instant)
            _, whereabouts = npc_presence_facts(npc_id, npc, location_id, instant, None, move)
            [fact] = await describe_whereabouts([(npc_id, npc, whereabouts)], instant, content=content)
            refusal += f" {npc['name']} is {whereabouts_text(fact)}."
        raise ToolError(refusal)
