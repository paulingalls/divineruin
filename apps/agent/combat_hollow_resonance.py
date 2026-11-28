"""Transaction-local caster totals shared by casts, deaths, pause and wrap."""

import combat_spatial
from hollow_resonance import apply_corruption_aura


def cast_bonus(state, caster, spell) -> int:
    auras = []
    origin = None
    if state is not None:
        sources = [p for p in state.participants if p.type == "enemy" and p.hollow is not None and p.is_standing]
        if sources:
            spatial = combat_spatial.require_spatial(state)
            origin = combat_spatial.position(spatial, caster.player_id)
            auras = [(combat_spatial.position(spatial, p.id), p.hollow["corruption_aura"]) for p in sources]
    return apply_corruption_aura(0, spell.focus_cost, caster.corruption_level, origin, auras)


def working_total(state, player_id: str) -> int | None:
    return getattr(state, "_resonance_totals", {}).get(player_id)


def current_total(state, caster) -> int:
    total = working_total(state, caster.player_id)
    return caster.resonance.current if total is None else total


def stage_total(state, player_id: str, total: int) -> None:
    if state is not None:
        if not hasattr(state, "_resonance_totals"):
            state._resonance_totals = {}
        state._resonance_totals[player_id] = total


def take_totals(state):
    totals = getattr(state, "_resonance_totals", {})
    if hasattr(state, "_resonance_totals"):
        delattr(state, "_resonance_totals")
    return totals
