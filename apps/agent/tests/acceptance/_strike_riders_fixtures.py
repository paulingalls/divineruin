import json
from collections.abc import AsyncIterator

import pytest
from acceptance._opportunity_strike_fixtures import participant
from acceptance.combat_harness_helpers import pos
from acceptance.mawling_harness import MawlingHarness
from acceptance.test_self_buff_electives import enter_bandit_fight, equip
from weapon_fixtures import DAGGER

import combat_spatial
import combat_structures

CRIPPLING = "rogue_crippling_strike"
STUDY = "rogue_exploit_weakness"


@pytest.fixture
async def rogue(reset_db_pool: str) -> AsyncIterator[MawlingHarness]:
    walk = MawlingHarness()
    try:
        await walk.prepare((8, 8), companion=None)
        walk.encounter_id = "bandit_ambush"
        await walk.pool.execute(
            "UPDATE players SET data = data || $2::jsonb WHERE player_id = $1",
            walk.players[0],
            json.dumps({"class": "rogue", "equipment": {"main_hand": DAGGER}}),
        )
        await equip(walk, CRIPPLING)
        await equip(walk, STUDY)
        yield walk
    finally:
        await walk.close()


async def enter_ambush(walk: MawlingHarness, *, ally_x: int = 0) -> tuple[str, str]:
    foe = await enter_bandit_fight(walk)
    state = await walk.reload()
    walk.enemies = [p.id for p in state.participants if not p.is_ally]
    other = next(p for p in state.participants if p.id != foe and p.creature_id == "bandit")
    other.hp_current = other.hp_max = 100
    placements = {enemy: pos(80) for enemy in walk.enemies}
    placements.update({foe: pos(0), other.id: pos(3), walk.players[0]: pos(0), walk.players[1]: pos(ally_x)})
    combat_spatial.require_spatial(state)["positions"].update(placements)
    await walk.persist()
    return foe, other.id


def study(actor: str, *targets: str, action: str = STUDY) -> dict:
    return {
        "kind": "ability",
        "actor_id": actor,
        "action": action,
        "targets": list(targets),
        "argument_type": "",
        "reshape": [],
    }


async def study_refuses_nonstanding_foes(rogue: MawlingHarness, invalid: str, *, wall_kind: str | None = None) -> None:
    actor, ally = rogue.players
    foe, other = await enter_ambush(rogue)
    state = await rogue.reload()
    target = participant(state, foe)
    if invalid == "zero_hp":
        target.hp_current = 0
    if invalid == "fallen":
        target.is_fallen = True
    if invalid == "dead":
        target.is_dead = True
    if wall_kind is not None:
        wall = combat_structures.add_wall(state, "wall", "Barrier", pos(35), {"x": 35, "y": 10, "z": 0}, kind=wall_kind)
        foe = wall.id
    await rogue.persist()
    targets = {"empty": [], "multiple": [foe, other], "self": [actor], "ally": [ally], "missing": ["unknown"]}
    before = await rogue.snapshot()
    error = await rogue.command(
        "declare_phase", {"declarations": [study(actor, *targets.get(invalid, [foe]))]}, error=True
    )
    assert "standing foe" in error or (invalid == "missing" and "unknown" in error.lower())
    assert await rogue.snapshot() == before
