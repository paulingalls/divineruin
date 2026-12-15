"""Register Zhael's roll abilities without loading gameplay during pack admission."""

from __future__ import annotations

from types import ModuleType
from typing import TYPE_CHECKING

from ability_registry import AbilityRegistration, RollIntervention
from zhael_fate_core import ROLL_ABILITIES, Candidates

if TYPE_CHECKING:
    from asyncpg import Connection

    from roll_interventions import Keep
    from session_data import SessionData


async def _candidates(
    session: SessionData, *, queries: ModuleType, conn: Connection | None, roller: tuple[str, dict] | None
) -> Candidates:
    from zhael_fate import candidates

    return await candidates(session, queries=queries, conn=conn, roller=roller)


async def _activate(session: SessionData, ability_id: str, offer_id: str | None, keep: Keep | None) -> str | tuple:
    from zhael_fate import activate

    return await activate(session, ability_id, offer_id, keep)


def register() -> AbilityRegistration:
    return AbilityRegistration(
        key="zhael_fate",
        roll_intervention=RollIntervention(ROLL_ABILITIES, _candidates, _activate),
    )
