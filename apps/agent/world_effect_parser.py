"""Decode authored world effects without gameplay or session dependencies."""

import re
from typing import Literal

from player_flag_effect import parse_flag_effect
from reputation import reputation_shift
from world_flags import flag_key

PATRON_WHISPER = "god_whisper:player_patron"

WorldEffect = (
    tuple[Literal["player_flag"], str, bool | int | str]
    | tuple[Literal["disposition"], str, int]
    | tuple[Literal["reputation"], str, str, int]
    | tuple[Literal["move_npc"], str, str]
    | tuple[Literal["event", "world_flag", "unlock_location", "offer_quest", "start_quest", "grant_item"], str]
)


def parse_world_effect(effect: str) -> WorldEffect:
    if effect.startswith("set_flag:"):
        flag, value = parse_flag_effect(effect)
        return "player_flag", flag, value
    if match := re.fullmatch(r"(\w+)_disposition\s*([+-]\d+)", effect):
        return "disposition", match[1], int(match[2])
    if match := re.fullmatch(r"(\w+)_reputation\s+(\w+)", effect):
        try:
            delta = reputation_shift(match[2])
        except ValueError as exc:
            raise ValueError(f"Unknown reputation world effect: {effect}") from exc
        return "reputation", match[1], match[2], delta
    if effect == f"event:{PATRON_WHISPER}":
        return "event", PATRON_WHISPER

    verb, _, target = effect.partition(":")
    if verb == "move_npc":
        match = re.fullmatch(r"([a-zA-Z0-9_-]+):([a-zA-Z0-9_-]+)", target)
        if match is None:
            raise ValueError(f"Invalid move_npc effect: {effect!r}")
        return "move_npc", match[1], match[2]
    if verb == "set_world_flag":
        return "world_flag", flag_key(target)
    if verb in ("unlock_location", "offer_quest", "start_quest", "grant_item"):
        if not re.fullmatch(r"[a-zA-Z0-9_-]+", target):
            raise ValueError(f"Invalid {verb} effect: {effect!r}")
        return verb, target
    raise ValueError(f"Unknown world effect: {effect}")
