"""Decide cast admission, costs, and effects from loaded facts."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from typing import TYPE_CHECKING

import event_types as E
from cast_modifiers import resolve_overreach_echo, ward_combat_modifiers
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

    from hollow_echo import HollowEchoResult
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


@dataclass(frozen=True)
class CastEffectFacts:
    ward_active: bool = False
    patron_rows: Sequence[dict] = ()
    vaelti_advantage: bool = False
    simplest_mysteries: bool = False
    suppress_resonance_changed: bool = False
    cantrip_dice: str | None = None
    riders: Mapping[str, str | dict] = field(default_factory=dict)


@dataclass(frozen=True)
class CastEffects:
    packet: dict
    sound_payload: dict[str, str]
    event_kinds: tuple[str, ...]
    echo_candidates: tuple[HollowEchoResult, ...]


def _echo_choice_count(facts: CastEffectFacts) -> int:
    count = next((row["value"] for row in facts.patron_rows if row["kind"] == "echo_roll_choice"), 1)
    if count not in (1, 2):
        raise ValueError(f"Unsupported Echo choice count: {count}")
    return count


def echo_roll_count(cost: CastCost, facts: CastEffectFacts) -> int:
    """Return the number of d20s the shell must draw in order."""
    if cost.band != "overreach":
        return 0
    return max(_echo_choice_count(facts), 2 if facts.vaelti_advantage else 1)


def cast_effects(cost: CastCost, spell: Spell, facts: CastEffectFacts, rolls: tuple[int, ...]) -> CastEffects:
    """Assemble the cast packet and choose its events from loaded facts and rolls."""
    demand = echo_roll_count(cost, facts)
    if len(rolls) != demand:
        raise ValueError(f"Expected {demand} Echo rolls, got {len(rolls)}")
    if (spell.spell_tier == "cantrip") != (facts.cantrip_dice is not None):
        raise ValueError("Cantrip damage dice must be supplied exactly for cantrips")

    packet = {
        "narration_cue": spell.narration_cue,
        "audio_cue": spell.audio_cue,
        "effect": spell.mechanics,
        "state": cost.band,
        "resonance_generated": cost.generated,
        "resonance_modifiers": ward_combat_modifiers(
            cost.band,
            facts.ward_active,
            patron_rows=facts.patron_rows,
            simplest_mysteries=facts.simplest_mysteries,
            spell_tier=spell.spell_tier,
            source=spell.source,
        ),
        "ward_active": facts.ward_active,
        **facts.riders,
    }
    if facts.cantrip_dice is not None:
        packet["damage_dice"] = facts.cantrip_dice

    events = [E.PLAY_SOUND]
    if cost.generated > 0 and not facts.suppress_resonance_changed:
        events.append(E.RESONANCE_CHANGED)

    candidates: tuple[HollowEchoResult, ...] = ()
    if demand:
        candidates = resolve_overreach_echo(
            cost.effective_resonance, facts.ward_active, rolls, choice_count=_echo_choice_count(facts)
        )
        # The background process voices these events in publication order.
        if facts.vaelti_advantage:
            events.append(E.VAELTI_ECHO_WARNING)
        if len(candidates) == 1:
            echo = candidates[0]
            packet["hollow_echo"] = {"band": echo.band, "name": echo.name, "effect": echo.effect}
            events.append(E.HOLLOW_ECHO_RESULT)
    return CastEffects(packet, {"sound_name": spell.sound_id}, tuple(events), candidates)
