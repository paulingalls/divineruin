"""Register Seasonal Attunement without loading gameplay dependencies at admission."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

from ability_registry import AbilityRegistration
from ability_roll_registry import DamageBonus

if TYPE_CHECKING:
    from asyncpg import Connection, Pool

    from world_season import Season


async def _load(player: dict | None, *, conn: Connection | Pool | None, skill: str | None) -> Season | None:
    import thyra_seasons

    if skill is None:
        return await thyra_seasons.season_for(player, conn=conn)
    return await thyra_seasons.skill_season(player, skill, conn=conn)


def _accepts_damage(damage_type: str | None) -> bool:
    from thyra_seasons import accepts_damage

    return accepts_damage(damage_type)


def _damage(player: dict | None, fact: object, _damage_type: str | None) -> int:
    from thyra_seasons import damage_bonus

    return damage_bonus(player, cast("Season | None", fact))


def _healing(fact: object, heals: int) -> int:
    from thyra_seasons import healing_bonus

    return healing_bonus(cast("Season | None", fact), heals)


def _skill(player: dict, fact: object, skill: str) -> int:
    from thyra_seasons import skill_bonus

    return skill_bonus(player, cast("Season | None", fact), skill)


def register() -> AbilityRegistration:
    return AbilityRegistration(
        "thyra_seasons",
        player_roll_facts=_load,
        damage_bonus=DamageBonus(_accepts_damage, _damage),
        healing_bonus=_healing,
        skill_bonus=_skill,
    )
