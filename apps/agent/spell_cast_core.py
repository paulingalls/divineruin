"""Decide cast admission and plan resource changes from loaded facts."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import TYPE_CHECKING

from caster_state import ConcentrationState
from resonance import (
    ResState,
    apply_primal_reduction,
    apply_resonance_decay,
    calculate_resonance_generated,
    get_resonance_state,
)
from resource_cost_core import pool_refusal
from terrain import is_earth_or_stone, is_natural, resonance_base
from tool_ids import id_refusal
from veil_ward import halve_generation
from veythar_wellspring_core import state as wellspring_state

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence, Set

    from spells import Spell


REVIVAL_SPELL_IDS = frozenset({"divine_revivify"})


def unknown_spell_reason(spell_id: str) -> str:
    return f"Unknown spell: {spell_id!r}"


@dataclass(frozen=True)
class CastTargets:
    caster_id: str
    target_id: str | None
    target_ids: Sequence[str] | None
    rows: Mapping[str, dict]


def gate_cast(
    player: dict,
    known_spell_ids: Set[str],
    spell_id: str,
    spell: Spell | None,
    *,
    prepared_reaction: bool = False,
    targets: CastTargets | None = None,
) -> Spell | str:
    """Return the admitted spell or its first refusal for the facts supplied."""
    if targets is not None:
        ids = () if targets.target_id is None else (targets.target_id,)
        for target_id in (*ids, *(targets.target_ids or ())):
            reason = id_refusal(target_id, "target_id")
            if reason is not None:
                return reason
    if spell is None:
        return unknown_spell_reason(spell_id)
    if not prepared_reaction and spell.reaction_window is not None:
        return f"{spell.name} is cast as a reaction during its open combat window."
    if prepared_reaction and spell.reaction_window is None:
        return f"{spell.name} has no reaction window."
    if spell.id not in known_spell_ids:
        return f"{spell.id} isn't a spell you know"
    armed = wellspring_state(player).get("armed", False)
    cost = effective_focus_cost(spell.focus_cost, wellspring_armed=armed)
    reason = pool_refusal(player, "focus", cost, label=spell.name)
    if reason is not None:
        return reason
    if targets is not None and spell_id in REVIVAL_SPELL_IDS:
        target_id = targets.target_id
        row = player if target_id is None or target_id == targets.caster_id else targets.rows.get(target_id)
        if row is None:
            return f"Unknown target: {target_id}"
        if row.get("hollow_killed"):
            return f"{spell_id} cannot reach the corpse — it is Hollow-killed."
    return spell


@dataclass(frozen=True)
class CastCost:
    focus_cost: int
    focus_after: int
    focus_saved: int
    ordinary_generation: int
    generated: int
    effective_resonance: int
    new_resonance: int | None
    band: ResState
    release_spell_id: str | None
    concentration: ConcentrationState | None


def effective_focus_cost(authored_cost: int, *, wellspring_armed: bool) -> int:
    return 0 if wellspring_armed else authored_cost


def generated_resonance(
    spell: Spell,
    *,
    race: str | None = None,
    terrain: str | None = None,
    korath_reduction: int = 0,
    patron_steps: int = 0,
    hollow_bonus: int = 0,
    ward_active: bool = False,
) -> int:
    """Preview the generation that reaches the patron's cast-time adjustments."""
    base = resonance_base(terrain) if spell.source == "primal" else None  # type: ignore[arg-type]
    steps = patron_steps if base is not None and terrain is not None and is_natural(terrain) else 0
    if steps:
        base = max(Decimal(0), Decimal(str(base)) + Decimal("0.1") * steps)
    generated = spell.resonance_by_source.get(spell.source)
    if generated is None:
        if steps:
            raise ValueError("Patron primal multiplier requires catalog generation")
        generated = calculate_resonance_generated(spell.focus_cost, spell.source, terrain=terrain)
    elif base is not None:
        # Decimal preserves half-up ties such as farmland's 1.5.
        generated = int(
            (Decimal(generated) * Decimal(str(base)) / Decimal("0.2")).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
        )
    if race == "korath" and spell.source == "primal" and is_earth_or_stone(terrain) and generated > 0:  # type: ignore[arg-type]
        generated = apply_primal_reduction(generated, korath_reduction)
    if type(generated) is not int or generated < 0:
        raise ValueError("generation: expected nonnegative integer")
    generated += hollow_bonus
    return halve_generation(generated) if ward_active else generated


def cast_cost(
    spell: Spell,
    *,
    focus: int,
    resonance: int,
    patron_adjusted_generation: int,
    race: str | None = None,
    concentration: ConcentrationState | None = None,
    flickering_bonus: int = 0,
    in_combat: bool = False,
    human_decay_bonus: int = 0,
    hollow_combat_total: int | None = None,
    wellspring_armed: bool = False,
    combat_id: str | None = None,
    round_number: int | None = None,
) -> CastCost:
    focus_cost = effective_focus_cost(spell.focus_cost, wellspring_armed=wellspring_armed)
    focus_saved = spell.focus_cost - focus_cost
    generated = patron_adjusted_generation * (2 if focus_saved > 0 else 1)

    standing = resonance if hollow_combat_total is None else hollow_combat_total
    # Combat WRAP owns decay while an encounter is active.
    if generated > 0 and not in_combat:
        standing = apply_resonance_decay(standing, human_decay_bonus if race == "human" else 0)
    effective = standing + generated

    release_spell_id = None
    update = None
    if spell.concentration:
        release_spell_id = concentration.spell_id if concentration is not None else None
        update = ConcentrationState(spell.id, combat_id=combat_id, started_round=round_number)

    return CastCost(
        focus_cost=focus_cost,
        focus_after=focus - focus_cost,
        focus_saved=focus_saved,
        ordinary_generation=patron_adjusted_generation,
        generated=generated,
        effective_resonance=effective,
        new_resonance=effective if generated > 0 else None,
        band=get_resonance_state(effective, flickering_bonus=flickering_bonus),
        release_spell_id=release_spell_id,
        concentration=update,
    )
