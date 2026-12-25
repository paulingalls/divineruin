# proof-family: combat
"""Warrior multi-target abilities through the registered combat commands."""

from collections.abc import AsyncIterator
from unittest.mock import patch

import pytest
from acceptance._capstone_helpers import _d20, _damage_die
from acceptance.combat_harness_helpers import mock_combat_agent_factory as mock_combat_agent_factory
from acceptance.combat_harness_helpers import pos
from acceptance.gnasher_harness import GnasherHarness
from acceptance.test_martial_core_kit import declare, enter
from acceptance.test_opportunity_strike import participant
from acceptance.test_self_buff_electives import discovered, receipt, stamina

import ability_persistence
import combat_enhancers
import combat_spatial
import conditions

CLEAVE = "warrior_cleaving_blow"
WHIRLWIND = "warrior_whirlwind"


@pytest.fixture
async def warrior(reset_db_pool: str, request: pytest.FixtureRequest) -> AsyncIterator[GnasherHarness]:
    walk = GnasherHarness()
    try:
        await walk.prepare(getattr(request, "param", (10,)), companion=None)
        walk.encounter_id = "bandit_ambush"
        yield walk
    finally:
        await walk.close()


async def battlefield(
    walk: GnasherHarness, ability: str, distances: tuple[int, ...], *, actor: str | None = None
) -> list[str]:
    actor = walk.players[0] if actor is None else actor
    await ability_persistence.set_elective_equipped(actor, ability, True, conn=walk.pool)
    await enter(walk)
    state = await walk.reload()
    foes = sorted(p.id for p in state.participants if p.creature_id == "bandit")
    combat_spatial.place(state, actor, pos(0))
    for foe in state.participants:
        if not foe.is_ally:
            foe.hp_current = foe.hp_max = 100
            foe.ac = 10
            combat_spatial.place(state, foe.id, pos(80))
    for foe, distance in zip(foes, distances, strict=False):
        combat_spatial.place(state, foe, pos(distance))
    await walk.persist()
    return foes


@pytest.mark.parametrize(
    ("faces", "blinded", "expected_faces", "expected_damage"),
    [
        ((8, 16), False, (16, 8), (5, 7)),
        ((16, 8), True, (16, 8), (5, 7)),
        ((8, 16), True, (8, 8), (5, 7)),
        ((1, 20), False, (20, 1), (11, 0)),
    ],
)
async def test_cleave_uses_the_shared_pair_in_declaration_order(
    warrior: GnasherHarness,
    faces: tuple[int, int],
    blinded: bool,
    expected_faces: tuple[int, int],
    expected_damage: tuple[int, int],
) -> None:
    first, second, *_ = await battlefield(warrior, CLEAVE, (3, 5))
    state = await warrior.reload()
    prone = participant(state, second)
    prone.conditions = conditions.apply_condition(prone.conditions, "prone")
    prone.ac = 5 if blinded else 15
    participant(state, first).ac = 5
    if blinded:
        attacker = participant(state, warrior.players[0])
        attacker.conditions = conditions.apply_condition(attacker.conditions, "blinded")
    await warrior.persist()
    await declare(warrior, (await discovered(warrior, CLEAVE))["id"], [second, first])
    actor = warrior.players[0]
    before = await stamina(actor)
    with (
        patch("check_resolution.dice_roll", side_effect=[_d20(face) for face in faces]) as d20,
        patch("check_resolution_attack.dice_roll", side_effect=[_damage_die(4), _damage_die(6)]) as damage,
    ):
        result = receipt(await warrior.drain(), actor)
    assert d20.call_count == 2
    assert [call.args[0] for call in damage.call_args_list] == ["1d8", "1d8"]
    assert [(s["target_id"], s["roll"], s["damage"]) for s in result["attacks"]] == list(
        zip((second, first), expected_faces, expected_damage, strict=True)
    ), result
    assert result["damage"] == sum(expected_damage)
    assert result["critical"] is (faces[1] == 20)
    state = await warrior.reload()
    assert [participant(state, foe).hp_current for foe in (second, first)] == [100 - n for n in expected_damage]
    assert await stamina(actor) == before - 4


@pytest.mark.parametrize(("falls", "reach"), [(False, 5), (True, 5), (False, 10)])
async def test_whirlwind_reaches_each_foe_once(warrior: GnasherHarness, falls: bool, reach: int) -> None:
    actor = warrior.players[0]
    if reach == 10:
        await warrior.pool.execute(
            """UPDATE players SET data = jsonb_set(data, '{equipment,main_hand,properties}', '["reach"]')
               WHERE player_id = $1""",
            actor,
        )
    first, second, third, outside = await battlefield(warrior, WHIRLWIND, (2, 3, reach, reach + 1))
    state = await warrior.reload()
    participant(state, actor).enhancers = [combat_enhancers.EXTRA_ATTACK]
    state.participants.reverse()
    state.initiative_order.reverse()
    if falls:
        participant(state, first).hp_current = 2
    await warrior.persist()
    await declare(warrior, (await discovered(warrior, WHIRLWIND))["id"], [])
    before = await stamina(actor)
    with (
        patch("check_resolution.dice_roll", side_effect=[_d20(face) for face in (15, 16, 17)]) as d20,
        patch("check_resolution_attack.dice_roll", side_effect=[_damage_die(face) for face in (4, 6, 8)]) as damage,
    ):
        result = receipt(await warrior.drain(), actor)
    assert d20.call_count == damage.call_count == 3
    assert [(s["target_id"], s["roll"]) for s in result["attacks"]] == [(first, 15), (second, 16), (third, 17)]
    assert [s["damage"] for s in result["attacks"]] == [5, 7, 9]
    assert result["damage"] == 21
    state = await warrior.reload()
    assert [participant(state, foe).hp_current for foe in (first, second, third, outside)] == [
        0 if falls else 95,
        93,
        91,
        100,
    ]
    assert combat_spatial.position(combat_spatial.require_spatial(state), actor) == pos(0)
    assert await stamina(actor) == before - 5
