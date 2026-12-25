# proof-family: combat
"""Targeting boundaries for concealed players and the actions that reveal them."""

from unittest.mock import patch

import pytest
from acceptance._capstone_helpers import _d20, _damage_die
from acceptance.combat_harness_helpers import mock_combat_agent_factory as mock_combat_agent_factory
from acceptance.gnasher_harness import GnasherHarness
from acceptance.seeds import seed_known_spells
from acceptance.test_martial_core_kit import weapon_attack
from acceptance.test_self_buff_electives import bandit_attack, declare, enter_bandit_fight, equip, receipt
from acceptance.test_taunt import fight as fight
from acceptance.test_vanish import VANISH, vanish
from acceptance.test_vanish import walk as walk
from weapon_fixtures import DAGGER

import ability_persistence
import db_queries

GIFT = "syrath_shadow_veil"


async def veil(walk: GnasherHarness) -> None:
    await walk.pool.execute(
        """UPDATE players SET data = data || '{"divine_favor":{"patron":"syrath","level":10,"max":100}}'
        WHERE player_id = $1""",
        walk.players[0],
    )
    result = await walk.command("activate", {"id": GIFT})
    assert result["concealment"]["concealed"] is True


@pytest.mark.parametrize("attack_kind", ["weapon", "spell", "departed_spell", "departed_weapon"])
async def test_vanished_attacker_becomes_targetable(walk: GnasherHarness, attack_kind: str) -> None:
    rogue, ally = walk.players
    await equip(walk, VANISH)
    await seed_known_spells(walk.pool, rogue, ("arcane_bolt",))
    foe = await enter_bandit_fight(walk)
    await declare(walk, vanish(rogue))
    await walk.drain()
    weapon = attack_kind.endswith("weapon")
    departed = attack_kind.startswith("departed")
    if weapon:
        attack = weapon_attack(rogue, foe, "", weapon=DAGGER["name"])
    else:
        attack = {"kind": "ability", "actor_id": rogue, "action": "arcane_bolt", "targets": [foe], "argument_type": ""}
    actions = [attack]
    if departed:
        state = await walk.reload()
        ally_actor = state.get_participant(ally)
        victim = state.get_participant(foe)
        assert ally_actor is not None and victim is not None
        ally_actor.initiative = 30
        victim.hp_current = 1
        await walk.persist()
        actions.append(weapon_attack(ally, foe, ""))
    await declare(walk, *actions)
    with (
        patch("check_resolution.dice_roll", return_value=_d20(15 if departed else 1)) as rolls,
        patch("check_resolution_attack.dice_roll", return_value=_damage_die(4)),
    ):
        result = receipt(await walk.drain(), rogue)
    if departed:
        rolls.assert_called_once()
        refused = result if weapon else result["cast"]["damage_result"]
        assert refused["resolved"] is False
    reveal = result["concealment"] if weapon else result["cast"]["concealment"]
    assert reveal["ended_by"] == ("cast" if departed and not weapon else "attack")
    row = await db_queries.get_player(rogue)
    assert row is not None and row["flags"]["concealed"] is False
    if departed:
        foe = next(p.id for p in (await walk.reload()).participants if p.creature_id == "bandit" and not p.is_fallen)
    await declare(walk, await bandit_attack(walk, foe, rogue))


@pytest.mark.parametrize(
    ("equipped", "target", "error"),
    [(False, "self", "learned"), (True, "ally", "only the rogue"), (True, "self", "Stamina")],
)
async def test_vanish_refuses_invalid_targets_or_payment(
    walk: GnasherHarness, equipped: bool, target: str, error: str
) -> None:
    rogue, ally = walk.players
    if equipped:
        await equip(walk, VANISH)
    await ability_persistence.update_player_resources(rogue, stamina=4, conn=walk.pool)
    await enter_bandit_fight(walk)
    before = await walk.snapshot()
    action = {**vanish(rogue), "targets": [rogue if target == "self" else ally]}
    if target == "ally":
        refusal = await walk.command("declare_phase", {"declarations": [action]}, error=True)
    else:
        await declare(walk, action)
        refusal = await walk.command("resolve_phase", {}, error=True)
    assert error.casefold() in refusal.casefold()
    state, players = await walk.snapshot()
    assert players == before[1]
    assert state["beat"] == "declaration" and not state["pending_declarations"]
    if target == "ally":
        assert state == before[0]
