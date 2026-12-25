# proof-family: combat
import pytest
from acceptance.defensive_reactions_harness import hp, reaction_packet
from acceptance.disruption_reactions_harness import (
    BARD,
    DOUBT,
    ambush,
    attack_damage,
    attacks,
    dice,
    focus,
    open_stage,
    spend,
)
from acceptance.test_bark_skin import blow
from acceptance.test_slippery_restrain import mock_combat_agent_factory as mock_combat_agent_factory


@pytest.mark.parametrize(("save_face", "saved"), [(18, False), (19, True), (20, True)])
async def test_dissonant_whisper(reset_db_pool, save_face, saved):
    async with ambush(BARD) as fight:
        if saved:
            state = await fight.reload()
            reactor = state.get_participant(fight.players[0])
            assert reactor is not None
            reactor.attributes["charisma"] = 30 if save_face == 20 else 14
            await fight.persist()
        await open_stage(fight, "pre_roll")
        remaining = await spend(fight, BARD)
        with dice(save_face, 18, 4), attack_damage(7, 7):
            packets = await fight.drain()
        hit = blow(packets)
        assert hit["hit"] is saved
        effect = reaction_packet(packets, BARD)
        assert (effect["save_type"], effect["save_dc"], effect["save_roll"], effect["save_modifier"]) == (
            "wisdom",
            21 if save_face == 20 else 13 if saved else 18,
            save_face,
            -2,
        )
        assert (effect["save_total"], effect["save_success"]) == (save_face - 2, saved)
        assert {"rally_bonuses", "success_override"}.isdisjoint(effect)
        assert hit["roll"] == (18 if saved else 4)
        assert await hp(fight) == ([93, 100] if saved else [100, 100])
        assert await focus(fight) == remaining


@pytest.mark.parametrize("saved", [False, True])
async def test_implant_doubt(reset_db_pool, saved):
    async with ambush(DOUBT) as fight:
        with dice(20, 20 if saved else 5, 19, 16), attack_damage(12, 7, 6):
            await open_stage(fight, "post_roll")
            remaining = await spend(fight, DOUBT)
            packets = await fight.drain()
        hit = blow(packets)
        assert hit["roll"] == (20 if saved else 16)
        assert (hit["hit"], hit["critical"], hit["damage"]) == (True, saved, 19 if saved else 6)
        effect = reaction_packet(packets, DOUBT)
        assert (effect["save_type"], effect["save_dc"], effect["save_success"]) == ("wisdom", 15, saved)
        assert await hp(fight) == [100, 81 if saved else 94]
        assert await focus(fight) == remaining
        assert [event["roll"] for event in attacks(fight)] == ([20] if saved else [20, 16])


@pytest.mark.parametrize(
    ("archetype", "defense", "expected"),
    [
        ("warrior", "warrior_brace_for_impact", 3),
        ("rogue", "rogue_uncanny_dodge", 4),
    ],
)
async def test_replacement_keeps_damage_reductions(reset_db_pool, archetype, defense, expected):
    from unittest.mock import patch

    from acceptance._capstone_helpers import _damage_die
    from acceptance.test_guardian_intercept import tool_receipt

    async with ambush(DOUBT, ally_archetype=archetype) as fight:
        with dice(18, 5, 19, 16), attack_damage(12, 8), patch("dice.roll", return_value=_damage_die(3)) as brace_die:
            await open_stage(fight, "post_roll")
            await spend(fight, DOUBT)
            receipt = await tool_receipt(fight, fight.players[1], "activate", {"id": defense})
            assert not receipt.is_error, receipt.output
            packets = await fight.drain()
        hit = blow(packets)
        assert (hit["roll"], hit["damage"]) == (16, expected)
        assert attacks(fight)[-1]["damage"] == expected
        assert await hp(fight) == [100, 100 - expected]
        if archetype == "warrior":
            brace_die.assert_called_once_with("1d6")
            assert reaction_packet(packets, defense)["damage_prevented"] == 5
