"""Decode the player-owned refusal and resolve companion assignment."""

from typing import Literal, NotRequired, TypedDict, cast

RefusalKind = Literal["soft", "hard"]
REFUSAL_FLAG = "companion_refusal"
PLAYER_INITIATED_FLAG = "companion_player_initiated"
REINVITATION_PREFIX = "companion_reinvitation:"
GUILD_HALL = "accord_guild_hall"
SOFT_LOCATIONS = frozenset({"millhaven", "greyvale_ruins_entrance", "greyvale_ruins_exterior"})


class CompanionRefusal(TypedDict):
    kind: RefusalKind
    companion_id: str
    asked_at_guild_hall: NotRequired[Literal[True]]


def get_companion_refusal(player: dict) -> CompanionRefusal | None:
    flags = player.get("flags", {})
    if REFUSAL_FLAG not in flags:
        return None
    refusal = flags[REFUSAL_FLAG]
    if (
        not isinstance(refusal, dict)
        or refusal.get("kind") not in ("soft", "hard")
        or not isinstance(refusal.get("companion_id"), str)
        or not refusal["companion_id"]
    ):
        raise RuntimeError("Invalid stored companion refusal")
    if "asked_at_guild_hall" in refusal and (refusal["kind"] != "hard" or refusal["asked_at_guild_hall"] is not True):
        raise RuntimeError("Invalid stored companion guild-hall ask")
    return cast(CompanionRefusal, refusal)


def refused_companion_present(refusal: CompanionRefusal, location_id: str) -> bool:
    if refusal["kind"] == "soft":
        return location_id in SOFT_LOCATIONS
    return location_id == GUILD_HALL and refusal.get("asked_at_guild_hall", False)


HARD_REFUSAL_LEAD = "companion_hard_refusal"


def can_seek_companion(refusal: CompanionRefusal, npc: dict) -> bool:
    return refusal["kind"] == "hard" and HARD_REFUSAL_LEAD in npc.get("knowledge", {})


def reinvitation_action(companion_id: str, option: Literal["seek", "invite"]) -> dict[str, str]:
    return {"choice_id": REINVITATION_PREFIX + companion_id, "option": option}


def stored_companion_id(player: dict) -> str:
    companion = player.get("companion")
    identity = companion.get("assigned_id") if isinstance(companion, dict) else None
    if not isinstance(identity, str) or not identity:
        raise ValueError("Player has no valid assigned companion stamp")
    return identity


def assigned_companion_id(player: dict) -> str | None:
    if get_companion_refusal(player) is not None:
        return None
    return stored_companion_id(player)
