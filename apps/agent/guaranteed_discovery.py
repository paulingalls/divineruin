"""Settle a guaranteed hidden element before the ordinary discovery roll."""

from collections.abc import Callable
from dataclasses import dataclass
from types import ModuleType
from typing import TYPE_CHECKING

from game_events import publish_hidden_revealed

if TYPE_CHECKING:
    from session_data import SessionData


@dataclass(frozen=True)
class DiscoveryResult:
    elements: list[dict]
    receipt: dict | None = None
    terminal: bool = False


async def discover(
    session: SessionData,
    location: dict,
    player: dict,
    skill: str,
    target: str,
    *,
    target_matches: Callable[[str, str], bool],
    db_mod: ModuleType,
    queries: ModuleType,
    mutations: ModuleType,
) -> DiscoveryResult:
    hidden = location.get("hidden_elements", [])
    element = next((element for element in hidden if element.get("guaranteed")), None)
    if element is None:
        return DiscoveryResult(hidden)
    elements = [other for other in hidden if other is not element]
    feature = element["attaches_to"].strip().lower()
    direct = target_matches(target, feature)
    element_id = element["id"]
    flag = f"{element_id}.discovered"
    if not direct and player.get("flags", {}).get(flag) is True:
        return DiscoveryResult(elements)

    actor_id = session.acting_player_id
    async with db_mod.transaction() as conn:
        locked = await queries.get_player(actor_id, conn=conn, for_update=True)
        session.validate_acting_player(actor_id)
        if locked is None:
            raise ValueError("Missing discovery actor")
        discovered = locked.get("flags", {}).get(flag) is True
        if not discovered:
            await mutations.set_player_flag(actor_id, flag, True, conn=conn)
    if not discovered:
        await publish_hidden_revealed(
            session.room,
            element_id=element_id,
            attaches_to=element["attaches_to"],
            description=element["description"],
            skill=skill,
            event_bus=session.event_bus,
        )
    receipt = {"outcome": "discovered", "element_id": element_id, "description": element["description"]}
    return DiscoveryResult(elements, receipt if direct or not discovered else None, terminal=direct)
