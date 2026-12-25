"""Decode the player flag effect shared by admission and quest execution."""

import re

COMPANION_MET = "companion_met"
ENGINE_TRUE_FLAGS = frozenset({COMPANION_MET})


def parse_flag_effect(effect: str) -> tuple[str, bool | int | str]:
    parts = effect.split(":")
    if len(parts) != 3 or parts[0] != "set_flag" or not re.fullmatch(r"\w+", parts[1]) or not parts[2].strip():
        raise ValueError(f"Malformed flag effect: {effect}")
    raw = parts[2]
    if re.fullmatch(r"\+\d+", raw):
        raise ValueError(f"Relative flag effect is unsupported: {effect}")
    if raw in ("true", "false"):
        return parts[1], raw == "true"
    return parts[1], int(raw) if re.fullmatch(r"-?\d+", raw) else raw
