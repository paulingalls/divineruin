"""Register Wellspring Echo's post-cast settlement."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ability_registry import AbilityRegistration

if TYPE_CHECKING:
    from asyncpg import Connection


KEY = "veythar_wellspring"


async def _settle(actor_id: str, packet: dict, *, conn: Connection) -> bool:
    from veythar_wellspring import settle

    return await settle(actor_id, packet, conn=conn)


def register() -> AbilityRegistration:
    return AbilityRegistration(KEY, post_cast=_settle)
