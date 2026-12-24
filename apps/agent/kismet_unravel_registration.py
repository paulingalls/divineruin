"""Register Unravel Fate without loading its gameplay module during admission."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ability_activation_registry import DirectActivation
from ability_registry import AbilityRegistration
from kismet_unravel_core import GIFT

if TYPE_CHECKING:
    from livekit.agents.voice import RunContext

    from session_data import SessionData


async def _activate(
    context: RunContext[SessionData], target_id: str | None, target_ids: list[str] | None, condition: str | None
) -> str:
    from kismet_unravel_fate import activate_direct

    return await activate_direct(context, target_id, target_ids, condition)


async def _project(_session: SessionData, _player: dict, result: dict) -> None:
    from kismet_unravel_fate import project_patron

    project_patron(result)


def register() -> AbilityRegistration:
    return AbilityRegistration(key=GIFT, direct_activation=DirectActivation((GIFT,), _activate), patron_query=_project)
