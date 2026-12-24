"""Patron cast adjustments, ward combat modifiers, and Hollow Echo rolls."""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING

from _gods_content import load_gods
from hollow_echo import resolve_hollow_echo
from resonance import get_state_modifiers
from terrain import is_natural
from veil_ward import WARD_DAMAGE_DIE_PENALTY, WARD_DC_PENALTY, WARD_ECHO_BONUS

if TYPE_CHECKING:
    from collections.abc import Sequence

    from hollow_echo import HollowEchoResult
    from patron_cast_context import PatronCastFacts
    from resonance import ResState
    from spells import Spell, SpellTier


def patron_modifiers(patron: str | None) -> list[dict]:
    if patron is None or patron == "none":
        return []
    for god in load_gods():
        if god["god_id"] == patron:
            return god["layer_2_resonance"]["modifiers"]
    raise ValueError(f"Unknown patron {patron!r}")


def apply_patron_generation(
    generated: int,
    spell: Spell,
    patron: str | None,
    *,
    terrain: str | None = None,
    facts: PatronCastFacts,
    player: dict,
) -> tuple[int, list[str]]:
    from patron_synergy import has_engine_synergy

    predicates = {
        "combat_aid": spell.combat_aid,
        "healing": spell.healing,
        "natural_ground": terrain is not None and is_natural(terrain),
        "primal_on_natural_ground": spell.source == "primal" and terrain is not None and is_natural(terrain),
        "hidden_or_stealthed": facts.is_concealed,
        "wrongdoer_target": facts.target_wronged_caster,
        "target_at_zero_hp": facts.targets_at_zero_hp,
        "unvisited_location": facts.first_stay,
    }
    applied = []
    for modifier in patron_modifiers(patron):
        if not predicates.get(modifier["applies_to"], False):
            continue
        kind, value = modifier["kind"], modifier["value"]
        if kind == "generation_delta":
            generated += value
            if (
                patron == "syrath"
                and modifier["applies_to"] == "hidden_or_stealthed"
                and has_engine_synergy(player, "syrath_silent_casting")
            ):
                generated -= 1
        elif kind == "generation_override":
            generated = value
        elif kind == "generation_multiplier":
            generated = int(Decimal(generated) * Decimal(str(value)))
        applied.append(modifier["applies_to"])
    return max(0, generated), applied


def ward_combat_modifiers(
    state: ResState,
    ward_active: bool,
    *,
    patron_rows: Sequence[dict],
    simplest_mysteries: bool,
    spell_tier: SpellTier,
    source: str,
) -> dict[str, int]:
    modifiers = get_state_modifiers(state)
    patron_effects = {m["kind"]: m["value"] for m in patron_rows}
    if source == "arcane" and "flickering_damage_dice" in patron_effects:
        flickering_dice = patron_effects["flickering_damage_dice"]
        if state == "flickering":
            modifiers["damage_dice"] = flickering_dice
        elif spell_tier == "cantrip" and simplest_mysteries:
            modifiers["damage_dice"] += flickering_dice
    if ward_active and not patron_effects.get("ward_penalty_immunity"):
        modifiers["damage_dice"] += WARD_DAMAGE_DIE_PENALTY
        modifiers["dc"] += WARD_DC_PENALTY
    return modifiers


def resolve_overreach_echo(
    effective_resonance: int,
    ward_active: bool,
    rolls: tuple[int, ...],
    *,
    choice_count: int,
) -> tuple[HollowEchoResult, ...]:
    ward_bonus = WARD_ECHO_BONUS if ward_active else 0
    # Kismet's choice preserves both candidates even when the caster has Fennick advantage.
    if choice_count == 2:
        return tuple(resolve_hollow_echo(roll, effective_resonance, ward_bonus=ward_bonus) for roll in rolls)
    advantage_roll = rolls[1] if len(rolls) == 2 else None
    return (resolve_hollow_echo(rolls[0], effective_resonance, ward_bonus=ward_bonus, advantage_roll=advantage_roll),)
