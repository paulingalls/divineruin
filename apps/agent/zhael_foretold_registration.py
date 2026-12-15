"""Register Foretold Words without loading its gameplay module during admission."""

from ability_registry import AbilityRegistration, SocialForecast


def _forecast() -> SocialForecast:
    import zhael_foretold_words

    return zhael_foretold_words


def register() -> AbilityRegistration:
    return AbilityRegistration(key="zhael_foretold_words", social_forecast=_forecast)
