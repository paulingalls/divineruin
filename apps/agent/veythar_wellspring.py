"""Wellspring Echo's durable arm and cast receipt."""

import asyncpg

import veythar_wellspring_core
from ability_registry import registration_for_key
from veythar_wellspring_core import ECHO as ECHO
from veythar_wellspring_core import state as state
from veythar_wellspring_registration import KEY

NAME = "Wellspring Echo"
_RECEIPT_KEY = "wellspring_echo"
ARMED_HINT = "Your next Focus-costing spell this session costs no Focus and generates double its normal Resonance."


def settlement_registered() -> bool:
    registration = registration_for_key(KEY)
    return registration is not None and registration.post_cast is not None


def armed_for_cast(player: dict) -> bool:
    return veythar_wellspring_core.armed_for_cast(player, settlement_registered=settlement_registered())


async def arm(player_id: str, *, conn: asyncpg.Connection) -> dict:
    from patron_gift_tools import write_state

    await write_state(player_id, {"spent": False, "armed": True}, gift_id=ECHO, conn=conn)
    return {"armed": True, "dm_cue": f"{NAME} is armed. {ARMED_HINT}"}


def decorate_cast(packet: dict, *, focus_saved: int, ordinary: int, generated: int) -> None:
    if focus_saved <= 0:
        return
    packet[_RECEIPT_KEY] = {
        "id": ECHO,
        "name": NAME,
        "focus_saved": focus_saved,
        "ordinary_resonance": ordinary,
        "resonance_generated": generated,
    }
    packet["dm_cue"] = (
        f"{NAME} saves {focus_saved} Focus. The spell generates {generated} Resonance, double its normal amount."
    )


async def settle(player_id: str, packet: dict, *, conn: asyncpg.Connection) -> bool:
    if _RECEIPT_KEY not in packet:
        return False
    from patron_gift_tools import write_state

    await write_state(player_id, {"spent": True}, gift_id=ECHO, conn=conn)
    return True
