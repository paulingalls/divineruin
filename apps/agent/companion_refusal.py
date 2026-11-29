"""Decode the player-owned refusal and resolve companion assignment."""

from typing import Literal, TypedDict, cast

from companion_profiles import select_companion_for_archetype

RefusalKind = Literal["soft", "hard"]
REFUSAL_FLAG = "companion_refusal"


class CompanionRefusal(TypedDict):
    kind: RefusalKind
    companion_id: str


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
    return cast(CompanionRefusal, refusal)


def assigned_companion_id(player: dict) -> str | None:
    if get_companion_refusal(player) is not None:
        return None
    return select_companion_for_archetype(player["class"])
