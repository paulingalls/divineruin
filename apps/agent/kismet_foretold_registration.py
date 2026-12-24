"""Register Foretold Words without loading its gameplay module during admission."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ability_activation_registry import SocialForecast
from ability_registry import AbilityRegistration

if TYPE_CHECKING:
    from session_data import SessionData


def _forecast() -> SocialForecast:
    import kismet_foretold_words

    return kismet_foretold_words


async def _project(session: SessionData, _player: dict, result: dict) -> None:
    from kismet_foretold_words import project_patron

    await project_patron(session, result)


def register() -> AbilityRegistration:
    return AbilityRegistration(key="kismet_foretold_words", social_forecast=_forecast, patron_query=_project)
