"""Decode the durable Wellspring Echo state."""

ECHO = "veythar_wellspring_echo"


def state(player: dict) -> dict[str, bool]:
    gifts = player.get("patron_gifts", {})
    if not isinstance(gifts, dict):
        raise ValueError("Malformed patron_gifts")
    entry = gifts.get(ECHO, {"spent": False})
    if isinstance(entry, dict):
        match entry:
            case {"spent": bool()} if len(entry) == 1:
                return entry
            case {"spent": False, "armed": True} if len(entry) == 2:
                return entry
    raise ValueError(f"Malformed patron ability state: {ECHO}")


def armed_for_cast(player: dict, *, settlement_registered: bool) -> bool:
    return state(player).get("armed", False) and settlement_registered
