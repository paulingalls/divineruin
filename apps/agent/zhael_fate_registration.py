"""Register Zhael's roll abilities without loading gameplay during pack admission."""

from __future__ import annotations

from types import ModuleType
from typing import TYPE_CHECKING

from ability_registry import AbilityRegistration, RollIntervention
from zhael_fate_core import FATE, LUCKY, ROLL_ABILITIES, Candidates, uses_spent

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


async def _project(_session: SessionData, player: dict, result: dict) -> None:
    gift = result["layer_1_gift"]
    if gift["id"] == FATE:
        from zhael_fate import availability

        gift.update(availability(player, gift))


def _fate_recharge(player: dict) -> tuple[dict, dict]:
    return {"uses_spent": uses_spent(player)}, {"uses_spent": 0}


def _lucky_recharge(player: dict) -> tuple[dict, dict]:
    from patron_ability_tools import spent_state

    return spent_state(player, LUCKY), {"spent": False}


def register() -> AbilityRegistration:
    return AbilityRegistration(
        key="zhael_fate",
        roll_intervention=RollIntervention(ROLL_ABILITIES, _candidates, _activate),
        patron_query=_project,
        recharge_states={FATE: _fate_recharge, LUCKY: _lucky_recharge},
    )
