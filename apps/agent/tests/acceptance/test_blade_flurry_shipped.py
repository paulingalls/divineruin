# proof-family: combat
"""Shipped content coverage for blade flurry."""

import pytest
from acceptance.gnasher_harness import GnasherHarness
from acceptance.test_architect_entomb import favor
from acceptance.test_blade_flurry import FACES, FLURRY, WEAPON, attack_events, bandit, rolls
from acceptance.test_blade_flurry import rogue as rogue
from acceptance.test_martial_core_kit import declare
from acceptance.test_opportunity_strike import participant
from acceptance.test_self_buff_electives import receipt, stamina
from acceptance.test_still_anchors import fresh_session
from acceptance.test_still_anchors import mock_combat_agent_factory as mock_combat_agent_factory

import check_resolution_attack

pytestmark = pytest.mark.pack_acceptance


async def test_remaining_swings_resume_once(rogue: GnasherHarness) -> None:
    target_id = await bandit(rogue)
    actor_id = rogue.players[0]
    actor = participant(await rogue.reload(), actor_id)
    weapon_mod = (
        check_resolution_attack.attack_modifier({"attributes": actor.attributes, "level": actor.level}, WEAPON)
        + actor.attack_mod
    )
    damage_mod = check_resolution_attack.weapon_attribute_modifier({"attributes": actor.attributes}, WEAPON)
    await favor(rogue)
    await declare(rogue, FLURRY, [target_id])
    spent = (await stamina(actor_id)) - 4
    with rolls(FACES, (3, 9, 4, 10, 5, 11)) as (d20, damage):
        assert (await rogue.command("resolve_phase", {}))["fate_offer"]["roller_id"] == actor_id
        assert (await rogue.command("resolve_phase", {}))["fate_offer"]["roller_id"] == actor_id
        saved = await rogue.reload()
        assert saved.ally_continuation
        cursor = saved.ally_continuation["attack"]
        assert len(cursor["summaries"]) == 1
        assert cursor["prepared"]["d20"]["modifier"] == weapon_mod - 2
        assert (d20.call_count, damage.call_count) == (4, 2)
        assert participant(saved, target_id).hp_current == 100 - (12 + damage_mod)
        assert await stamina(actor_id) == spent
        await fresh_session(rogue, saved)
        assert (await rogue.command("resolve_phase", {}))["fate_offer"]["roller_id"] == actor_id
        wrapped = await rogue.command("resolve_phase", {})
        result = receipt(wrapped["settled_fate"]["packets"], actor_id)
        assert [(s["roll"], s["sneak_attack_dice"], s["damage"]) for s in result["attacks"]] == [
            (15, "3d6", 12 + damage_mod),
            (16, "3d6", 14 + damage_mod),
            (17, "3d6", 16 + damage_mod),
        ]
        assert attack_events(rogue) == [(face, weapon_mod - 2) for face in FACES[1::2]]
        assert actor_id not in {packet["actor_id"] for packet in wrapped["packets"]}
        await rogue.command("resolve_phase", {}, error=True)
    assert d20.call_count == damage.call_count == 6
    final = await rogue.reload()
    assert final.ally_continuation is None
    assert participant(final, target_id).hp_current == 100 - (42 + 3 * damage_mod)
    assert await stamina(actor_id) == spent
