import pytest
from acceptance.mawling_harness import MawlingHarness
from acceptance.test_martial_core_kit import adjacent_foe, weapon_attack
from acceptance.test_still_anchors import mock_combat_agent_factory as mock_combat_agent_factory

from combat_agent import CombatAgent
from dice import scripted_rolls

pytestmark = pytest.mark.shipped_pack_pending


async def test_registered_attack_and_save_use_scripted_rolls(reset_db_pool: str) -> None:
    walk = MawlingHarness()
    try:
        await walk.prepare((1,), companion=None)
        entry = await walk.command("enter_mode", {"mode": "combat", "encounter_id": "bandit_ambush"})
        assert isinstance(walk.session.current_agent, CombatAgent)

        actor = walk.players[0]
        foe = await adjacent_foe(walk)
        await walk.command(
            "declare_phase",
            {
                "declarations": [
                    weapon_attack(actor, foe, ""),
                    *[
                        {"kind": "defend", "actor_id": p["id"], "reshape": []}
                        for p in entry["participants"]
                        if p["id"] != actor
                    ],
                ]
            },
        )

        with scripted_rolls({20: 19, 8: [3]}):
            attack = next(packet for packet in await walk.drain() if packet["actor_id"] == actor)
            assert (attack["roll"], attack["attack_total"]) == (19, 21)
            assert attack["hit"] is True
            assert (attack["damage"], attack["target_hp_status"]) == (4, "healthy")
            assert attack["target_fallen"] is False
            target = (await walk.reload()).get_participant(foe)
            assert target is not None and target.hp_current == 96

            save = await walk.command(
                "check", {"roll": {"kind": "save", "save_type": "dexterity", "dc": 15, "effect_on_fail": "stumble"}}
            )
            assert (save["roll"], save["modifier"], save["total"], save["dc"]) == (19, 4, 23, 15)
            assert (save["outcome"], save["effect_applied"]) == ("success", None)
    finally:
        await walk.close()
