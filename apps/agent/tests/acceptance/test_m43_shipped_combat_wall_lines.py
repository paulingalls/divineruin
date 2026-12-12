"""Shipped content coverage for combat wall lines."""

from unittest.mock import patch

import pytest
from acceptance._capstone_helpers import _d20, _damage_die, _resolve_round
from acceptance._spatial_helpers import pos
from acceptance._spatial_helpers import spatial_entry as spatial_entry
from acceptance._structure_helpers import _refuses, _reload, _save_and_reload, _strike
from acceptance.test_choir_encounter import search
from acceptance.test_combat_wall_lines import ability, wall
from voice_condition_fixtures import participant

import combat_spatial
from combat_turn import declare_phase

pytestmark = pytest.mark.pack_acceptance


@pytest.mark.parametrize(
    ("encounter", "enemy", "action"),
    [
        ("bandit_ambush", "bandit_1", "Short Sword"),
        ("bandit_ambush", "bandit_1", "Light Crossbow"),
        ("cult_cell", "cult_fanatic_1", "Inflict Wounds"),
        ("hollow_choir", "choir_zone", "Dissonant Chord"),
        ("hollow_choir", "choir_zone", "Stolen Melody"),
    ],
)
async def test_enemy_direct_attack_or_condition_uses_the_same_line(spatial_entry, encounter, enemy, action) -> None:
    ctx, _ = await spatial_entry(encounter=encounter)
    if enemy == "choir_zone":
        await search(ctx)
    state = ctx.userdata.combat_state
    player = ctx.userdata.player_id
    combat_spatial.place(state, enemy, pos())
    combat_spatial.place(state, player, pos(12))
    wall(state)
    state = await _save_and_reload(ctx)
    charm = action == "Stolen Melody"
    declaration = ability(enemy, action, player) if charm else _strike(enemy, player, action)
    await _refuses(ctx, declaration, r"Slate Wall \(wall\)")
    combat_spatial.place(state, player, pos(2))
    hp = participant(state, player).hp_current
    await _save_and_reload(ctx)
    await declare_phase(ctx, [declaration])
    with (
        patch("check_resolution.dice_roll", return_value=_d20(1 if charm else 20)),
        patch("check_resolution_attack.dice_roll", return_value=_damage_die(3)),
        patch("dice.roll", return_value=_damage_die(3)),
    ):
        result = await _resolve_round(ctx)
    assert any(p["actor_id"] == enemy and p["resolved"] for p in result["packets"])
    recipient = participant(await _reload(ctx), player)
    if charm:
        assert any(p.get("condition_inflicted") == "charmed" for p in result["packets"])
        assert any(c["type"] == "charmed" for c in recipient.conditions)
    else:
        assert recipient.hp_current < hp
