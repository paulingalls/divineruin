# proof-family: combat
"""Shipped content coverage for combat wall lines areas."""

from random import Random
from unittest.mock import patch

import pytest
from _spell_heal_fixtures import spell_heal_walk as spell_heal_walk
from acceptance._capstone_helpers import _damage_die, _resolve_round
from acceptance._spatial_helpers import pos
from acceptance._spatial_helpers import spatial_entry as spatial_entry
from acceptance._structure_helpers import _reload, _save_and_reload, _strike
from acceptance.test_choir_encounter import search
from acceptance.test_combat_wall_lines_areas import wall
from combat.test_spell_damage_lands import spell_fight as spell_fight
from voice_condition_fixtures import participant

import check_resolution_save
import combat_spatial
from combat_turn import declare_phase

pytestmark = pytest.mark.pack_acceptance


@pytest.mark.parametrize(
    "encounter,enemy,action",
    [("hollow_choir", "choir_zone", "Memory Scream"), ("hollow_riftbreaker_boss", "riftbreaker", "Corruption Wave")],
)
async def test_enemy_areas_filter_from_the_acting_enemy(spatial_entry, encounter, enemy, action) -> None:
    ctx, _ = await spatial_entry(members=3, encounter=encounter)
    if enemy == "choir_zone":
        await search(ctx)
    state = ctx.userdata.combat_state
    blocked = ctx.userdata.player_id
    clear, outside = [p.id for p in state.participants if p.is_ally and p.id != blocked]
    for actor, point in [(enemy, pos()), (blocked, pos(12)), (clear, pos(5)), (outside, pos(0, 70))]:
        combat_spatial.place(state, actor, point)
    wall(state)
    state = await _save_and_reload(ctx)
    before = {actor: participant(state, actor).hp_current for actor in (clear, blocked, outside)}
    original = check_resolution_save.resolve_saving_throw

    def fixed_save(*args, **kwargs):
        # Pass the Riftbreaker's turn-start field save, fail the delivered effect's save.
        return original(*args, **{**kwargs, "rng": Random(5 if args[2] == 14 else 31)})

    await declare_phase(ctx, [_strike(enemy, blocked, action)])
    with (
        patch("check_resolution_save.resolve_saving_throw", side_effect=fixed_save),
        patch("dice.roll", return_value=_damage_die(3)),
    ):
        result = await _resolve_round(ctx)
    packet = next(p for p in result["packets"] if "targets" in p and p["actor_id"] == enemy)
    assert {r["target_id"] for r in packet["targets"]} == {clear, "wall"}
    saved = await _reload(ctx)
    assert participant(saved, blocked).hp_current == before[blocked]
    assert participant(saved, outside).hp_current == before[outside]
    assert participant(saved, clear).hp_current < before[clear]
