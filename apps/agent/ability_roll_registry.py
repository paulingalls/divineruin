"""Registered player roll facts and their damage, healing and skill bonuses."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol, TypeAlias

from ability_registry import installed_registrations

if TYPE_CHECKING:
    from asyncpg import Connection, Pool


JsonValue: TypeAlias = str | int | float | bool | list["JsonValue"] | dict[str, "JsonValue"] | None


class PlayerRollFactLoader(Protocol):
    async def __call__(
        self, player: dict | None, *, conn: Connection | Pool | None, skill: str | None
    ) -> JsonValue: ...


@dataclass(frozen=True)
class DamageBonus:
    accepts: Callable[[str | None], bool]
    apply: Callable[[dict | None, object, str | None], int]


async def player_roll_facts(
    player: dict | None, *, conn: Connection | Pool | None = None, skill: str | None = None
) -> dict[str, JsonValue]:
    return {
        registration.key: await load(player, conn=conn, skill=skill)
        for registration in installed_registrations()
        if (load := registration.player_roll_facts) is not None
    }


def has_damage_bonus(damage_type: str | None) -> bool:
    return any(
        bonus.accepts(damage_type)
        for registration in installed_registrations()
        if (bonus := registration.damage_bonus) is not None
    )


def damage_bonus(player: dict | None, roll_facts: Mapping[str, object], damage_type: str | None) -> int:
    return sum(
        bonus.apply(player, roll_facts.get(registration.key), damage_type)
        for registration in installed_registrations()
        if (bonus := registration.damage_bonus) is not None and bonus.accepts(damage_type)
    )


def healing_bonus(roll_facts: Mapping[str, object], heals: int = 1) -> int:
    return sum(
        bonus(roll_facts.get(registration.key), heals)
        for registration in installed_registrations()
        if (bonus := registration.healing_bonus) is not None
    )


def skill_bonus(player: dict, roll_facts: Mapping[str, object] | None, skill: str) -> int:
    facts = roll_facts if roll_facts is not None else {}
    return sum(
        bonus(player, facts.get(registration.key), skill)
        for registration in installed_registrations()
        if (bonus := registration.skill_bonus) is not None
    )
