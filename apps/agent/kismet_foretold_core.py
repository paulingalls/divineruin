"""Deterministic admission and check effects for Foretold Words."""

from dataclasses import dataclass
from typing import TypedDict

from rules_engine import dc_for_tier
from social_resolution import DISPOSITION_SHIFT, social_dc


class ForetoldWordsRefusal(ValueError):
    """A request refused by the Foretold Words rules."""


class Binding(TypedDict):
    skill: str
    dc: int


@dataclass(frozen=True)
class CheckEffect:
    roll_dc: int
    exact_dc: int | None


def validate_forecast(skill: str, difficulty: str) -> int:
    if skill not in DISPOSITION_SHIFT:
        raise ForetoldWordsRefusal(f"Unknown social skill: {skill!r}.")
    return dc_for_tier(difficulty.lower())


def bind_forecast(
    npc_id: str,
    skill: str,
    base_dc: int,
    *,
    entitled: bool,
    npc_exists: bool,
    disposition: str,
) -> Binding:
    if not entitled:
        raise ForetoldWordsRefusal("Foretold Words is available only to a Kismet bard or diplomat.")
    if not npc_exists:
        raise ForetoldWordsRefusal(f"Unknown NPC '{npc_id}'.")
    return Binding(skill=skill, dc=social_dc(base_dc, disposition))


def binding_effect(npc_id: str, skill: str, base_dc: int, binding: Binding | None) -> CheckEffect:
    if binding is None:
        return CheckEffect(roll_dc=base_dc, exact_dc=None)
    if binding["skill"] != skill:
        raise ForetoldWordsRefusal(f"Foretold Words binds the next check against {npc_id} to {binding['skill']}.")
    return CheckEffect(roll_dc=binding["dc"], exact_dc=binding["dc"])
