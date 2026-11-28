"""Patron cast adjustments, ward combat modifiers, and Hollow Echo rolls."""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING

from _gods_content import load_gods
from patron_synergy import has_engine_synergy
from spells import Spell, SpellTier
from terrain import is_natural

if TYPE_CHECKING:
    from hollow_echo import HollowEchoResult
    from patron_cast_context import PatronCastFacts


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
    state: str,
    ward_active: bool,
    *,
    resonance,
    veil_ward,
    player: dict,
    spell_tier: SpellTier,
    patron: str | None = None,
    source: str | None = None,
) -> dict[str, int]:
    """The state's net combat modifiers, with an active ward's -1 damage die / -1 DC folded in.

    spec magic.md:199-200. ``get_state_modifiers`` returns a fresh dict, so folding the penalty in
    never mutates the shared modifier table.
    """
    modifiers = resonance.get_state_modifiers(state)
    patron_effects = {m["kind"]: m["value"] for m in patron_modifiers(patron)}
    if source == "arcane" and "flickering_damage_dice" in patron_effects:
        flickering_dice = patron_effects["flickering_damage_dice"]
        if state == "flickering":
            modifiers["damage_dice"] = flickering_dice
        elif spell_tier == "cantrip" and has_engine_synergy(player, "veythar_simplest_mysteries"):
            modifiers["damage_dice"] += flickering_dice
    if ward_active and not patron_effects.get("ward_penalty_immunity"):
        modifiers["damage_dice"] += veil_ward.WARD_DAMAGE_DIE_PENALTY
        modifiers["dc"] += veil_ward.WARD_DC_PENALTY
    return modifiers


def resolve_overreach_echo(
    effective_resonance: int,
    race: str | None,
    ward_active: bool,
    *,
    dice_mod,
    hollow_echo,
    veil_ward,
    racial_mod,
    choice_count: int = 1,
) -> tuple[tuple[HollowEchoResult, ...], bool]:
    """Return ordered Echo candidates and whether to publish Vaelti's warning.

    At Overreach the Veil tears: auto-roll a d20 (spec magic.md:167-185). An active ward adds +4 to
    the roll (a milder result). The echo resolves against the caller's LOCAL ``effective_resonance``,
    never the unsynced session value.

    Vaelti Hyper-awareness (spec 246-252): advantage on the save — a SECOND d20, take the better, so
    the base roll is drawn first and the advantage roll second (existing dice mocks feed a sequence
    and depend on that order). ``vaelti_warned`` is returned rather than published here, because the
    1-round advance-warning event closes over ``session``, which this pure layer never sees.

    Zhael's choice replaces automatic Vaelti advantage: both benefits use two dice,
    and the player may keep the better result.
    """
    if choice_count not in (1, 2):
        raise ValueError(f"Unsupported Echo choice count: {choice_count}")
    roll = dice_mod.roll("d20").total
    advantage_roll = None
    vaelti_warned = False
    if race == "vaelti" and racial_mod.get_racial_resonance_modifier("vaelti", "echo_save_advantage"):
        advantage_roll = dice_mod.roll("d20").total
        vaelti_warned = True
    if choice_count == 2:
        second = advantage_roll if advantage_roll is not None else dice_mod.roll("d20").total
        return tuple(
            hollow_echo.resolve_hollow_echo(
                candidate, effective_resonance, ward_bonus=veil_ward.WARD_ECHO_BONUS if ward_active else 0
            )
            for candidate in (roll, second)
        ), vaelti_warned
    echo = hollow_echo.resolve_hollow_echo(
        roll,
        effective_resonance,
        ward_bonus=veil_ward.WARD_ECHO_BONUS if ward_active else 0,
        advantage_roll=advantage_roll,
    )
    return (echo,), vaelti_warned
