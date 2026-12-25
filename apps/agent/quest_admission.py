"""Read scheduled presence and gate facts for quest starts and offers."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import TYPE_CHECKING

from livekit.agents.llm import ToolError

import aethos_clock
from content_retirement import is_retired
from db_exit_queries import load_exit_facts
from db_quest_queries import has_quest_offer
from exit_policy import GateFacts
from quest_start_policy import start_refusal

if TYPE_CHECKING:
    from session_data import SessionData


async def require_quest_start(
    session: SessionData, quest_id: str, quest: dict, *, conn, queries, content, engine_start: bool
) -> None:
    present = offered = False
    facts = GateFacts()
    if not engine_start and not is_retired(quest):
        npcs = await queries.get_npcs_at_location(session.location_id, instant=aethos_clock.now(), conn=conn)
        present = any(npc["id"] == quest["giver"] for npc in npcs)
        offered = not present and await has_quest_offer(session.primary_player_id, quest_id, conn=conn)
        if (present or offered) and (requirement := quest.get("prerequisite")) is not None:
            facts = await load_exit_facts(session.present_member_ids, [requirement], conn=conn)

    match start_refusal(quest, giver_present=present, offered=offered, facts=facts, engine_start=engine_start):
        case "retired":
            raise ToolError(f"Quest '{quest_id}' is retired and cannot be started.")
        case "giver":
            giver = await content.get_npc(quest["giver"], conn=conn)
            if giver is None:
                raise RuntimeError(f"Quest {quest_id!r} references missing giver {quest['giver']!r}")
            raise ToolError(f"{giver['name']} offers this quest and isn't here right now.")
        case "timing":
            raise ToolError("The time for this quest has not come yet.")


async def quest_offers(
    primary_id: str, member_ids: Sequence[str], giver_ids: Iterable[str], *, queries
) -> dict[str | None, list[dict[str, str]]]:
    givers = sorted(set(giver_ids))
    quests = await queries.get_unstarted_quests_by_giver(primary_id, givers)
    facts = await load_exit_facts(member_ids, [quest["prerequisite"] for quest in quests if "prerequisite" in quest])
    offers: dict[str | None, list[dict[str, str]]] = {}
    for quest in quests:
        giver = quest["giver"] if quest["giver"] in givers else None
        if start_refusal(quest, giver_present=giver is not None, offered=quest["offered"], facts=facts) is None:
            offers.setdefault(giver, []).append({"id": quest["id"], "name": quest["name"]})
    return offers
