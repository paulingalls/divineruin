"""Seasonal Attunement at the healing, damage, and skill roll boundaries."""

from __future__ import annotations

import aethos_clock
from aethos_clock import Season
from patron_passives import acknowledged_passive

GIFT = "thyra_seasonal_attunement"
ACTIVE_BONUS: dict[Season, str] = {
    "spring": "+1 healing received per heal.",
    "summer": "+1 damage per fire or lightning roll.",
    "autumn": "+1 to Insight checks.",
    "winter": "+1 to Stealth checks.",
}
SKILL_SEASONS: dict[str, Season] = {"insight": "autumn", "stealth": "winter"}
DAMAGE_TYPES = {"fire", "lightning"}


def eligible(player: dict | None) -> bool:
    return player is not None and acknowledged_passive(player, "thyra", GIFT)


def season_for(player: dict | None) -> Season | None:
    return aethos_clock.season(aethos_clock.now()) if eligible(player) else None


def skill_season(player: dict | None, skill: str) -> Season | None:
    return season_for(player) if skill.lower() in SKILL_SEASONS else None


def healing_bonus(season: Season | None, heals: int = 1) -> int:
    return heals if season == "spring" else 0


def accepts_damage(damage_type: str | None) -> bool:
    return damage_type in DAMAGE_TYPES


def damage_bonus(player: dict | None, season: Season | None) -> int:
    if not eligible(player):
        return 0
    if season is None:
        raise ValueError("Seasonal Attunement damage roll requires the world season")
    return int(season == "summer")


def skill_bonus(player: dict, season: Season | None, skill: str) -> int:
    active = SKILL_SEASONS.get(skill)
    if active is None or not eligible(player):
        return 0
    if season is None:
        raise ValueError("Seasonal Attunement skill check requires the world season")
    return int(season == active)
