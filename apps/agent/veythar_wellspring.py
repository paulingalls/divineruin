"""Wellspring Echo's durable arm and cast receipt."""

from typing import TYPE_CHECKING

import asyncpg

from veythar_wellspring_core import ECHO as ECHO
from veythar_wellspring_core import state as state

if TYPE_CHECKING:
    from session_data import SessionData

NAME = "Wellspring Echo"
ARMED_HINT = "Your next Focus-costing spell this session costs no Focus and generates double its normal Resonance."


async def arm(player_id: str, *, conn: asyncpg.Connection) -> dict:
    from patron_gift_tools import write_state

    await write_state(player_id, {"spent": False, "armed": True}, gift_id=ECHO, conn=conn)
    return {"armed": True, "dm_cue": f"{NAME} is armed. {ARMED_HINT}"}


def decorate_cast(packet: dict, *, focus_saved: int, ordinary: int, generated: int) -> bool:
    if focus_saved <= 0:
        return False
    packet["wellspring_echo"] = {
        "id": ECHO,
        "name": NAME,
        "focus_saved": focus_saved,
        "ordinary_resonance": ordinary,
        "resonance_generated": generated,
    }
    packet["dm_cue"] = (
        f"{NAME} saves {focus_saved} Focus. The spell generates {generated} Resonance, double its normal amount."
    )
    return True


async def settle(player_id: str, *, conn: asyncpg.Connection) -> None:
    from patron_gift_tools import write_state

    await write_state(player_id, {"spent": True}, gift_id=ECHO, conn=conn)


async def publish_spend(session: "SessionData", player_id: str) -> None:
    from patron_ability_events import publish_patron_abilities

    await publish_patron_abilities(session.room, player_id, session.event_bus)
