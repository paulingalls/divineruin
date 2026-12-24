"""Foretold Words admission, binding and next-check DC."""

import pytest

from kismet_foretold_core import Binding, CheckEffect, bind_forecast, binding_effect, validate_forecast


@pytest.mark.parametrize(
    "skill,difficulty,disposition,dc",
    [
        ("persuasion", "moderate", "neutral", 12),
        ("deception", "Hard", "unfriendly", 19),
        ("intimidation", "moderate", "neutral", 12),
    ],
)
def test_forecast_binds_skill_and_dc(skill: str, difficulty: str, disposition: str, dc: int) -> None:
    base_dc = validate_forecast(skill, difficulty)
    assert bind_forecast("npc", skill, base_dc, entitled=True, npc_exists=True, disposition=disposition) == {
        "skill": skill,
        "dc": dc,
    }


@pytest.mark.parametrize(
    "skill,difficulty,error",
    [
        ("insight", "moderate", "Unknown social skill: 'insight'"),
        ("persuasion", "epic", "Unknown difficulty tier: 'epic'"),
    ],
)
def test_forecast_refuses_invalid_requests(skill: str, difficulty: str, error: str) -> None:
    with pytest.raises(ValueError, match=error):
        validate_forecast(skill, difficulty)


@pytest.mark.parametrize(
    "entitled,npc_exists,error",
    [
        (False, True, "available only to a Kismet bard or diplomat"),
        (True, False, "Unknown NPC 'npc'"),
        (False, False, "available only to a Kismet bard or diplomat"),
    ],
)
def test_forecast_refuses_ineligible_actor_or_unknown_npc(entitled: bool, npc_exists: bool, error: str) -> None:
    with pytest.raises(ValueError, match=error):
        bind_forecast("npc", "persuasion", 12, entitled=entitled, npc_exists=npc_exists, disposition="neutral")


@pytest.mark.parametrize(
    "binding,effect", [(None, CheckEffect(16, None)), (Binding(skill="persuasion", dc=12), CheckEffect(12, 12))]
)
def test_next_check_uses_the_bound_dc(binding: Binding | None, effect: CheckEffect) -> None:
    assert binding_effect("npc", "persuasion", 16, binding) == effect


def test_next_check_refuses_a_different_skill() -> None:
    with pytest.raises(ValueError, match="binds the next check against npc to persuasion"):
        binding_effect("npc", "deception", 16, Binding(skill="persuasion", dc=12))
