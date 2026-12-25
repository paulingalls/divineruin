# proof-family: combat
"""Shipped content coverage for disruption reactions guards."""

import pytest
from acceptance.defensive_reactions_harness import hp, reload_session
from acceptance.disruption_reactions_harness import (
    DOUBT,
    ambush,
    attack_damage,
    attacks,
    dice,
    open_stage,
    spend,
)
from acceptance.test_slippery_restrain import mock_combat_agent_factory as mock_combat_agent_factory

pytestmark = pytest.mark.pack_acceptance


async def test_implant_doubt_refuses_serenitys_touch(reset_db_pool):
    from acceptance.defensive_reactions_harness import defense_fight
    from acceptance.disruption_reactions_harness import activate
    from acceptance.test_still_anchors import declare, strike

    async with defense_fight("whisper", "still") as fight:
        (enemy,) = fight.enemies
        await declare(fight, actor_id=enemy, **strike(fight.players[0], action="Serenity's Touch"))
        window = await open_stage(fight, "pre_roll")
        assert window["action"] == "Serenity's Touch"
        before = await fight.snapshot()
        receipt = await activate(fight, DOUBT)
        assert receipt.is_error and "only answers enemy attack rolls" in receipt.output
        assert await fight.snapshot() == before
        assert DOUBT not in {reaction["id"] for reaction in window["reactions"]}


async def test_implant_doubt_refuses_rejection(reset_db_pool):
    from types import SimpleNamespace
    from unittest.mock import patch

    from acceptance.defensive_reactions_harness import defense_fight
    from acceptance.disruption_reactions_harness import activate
    from acceptance.test_still_anchors import declare, spell

    async with defense_fight("whisper", "still") as fight:
        (enemy,) = fight.enemies
        with patch("combat_recharge.roll", return_value=SimpleNamespace(total=6)):
            await declare(fight, kind="defend", reshape=[])
            await fight.drain()
        await declare(fight, actor_id=enemy, **spell("Rejection"))
        step = await fight.command("resolve_phase", {})
        assert step["next"]["waiting_on"] is None
        before = await fight.snapshot()
        receipt = await activate(fight, DOUBT)
        assert receipt.is_error and "only answers enemy attack rolls" in receipt.output
        assert await fight.snapshot() == before
        with patch("check_resolution.dice_roll", return_value=SimpleNamespace(total=20)):
            packets = await fight.drain()
        assert any(packet.get("action") == "Rejection" and packet["resolved"] for packet in packets)
        assert all(packet.get("ability_id") != DOUBT for packet in packets)
        encounter = (await fight.reload()).family_records["still"]
        assert encounter is not None and encounter["pending_rejection"] is None


async def test_fate_held_reroll_miss_opens_riposte_once_after_reload(reset_db_pool):
    from acceptance.test_bark_skin import keep_original

    async with ambush(DOUBT, fate=True, ally_archetype="skirmisher") as fight:
        with dice(18, 5, 17, 4, 18), attack_damage(7, 4):
            await open_stage(fight, "post_roll")
            await spend(fight, DOUBT)
            save = await fight.command("resolve_phase", {})
            held = await keep_original(fight, save["fate_offer"])
            assert (held["fate_offer"]["roll_kind"], held["fate_offer"]["die"]) == ("attack", 4)
            await reload_session(fight)
            # The resumed settle finishes the held reroll that missed; this call never saw it start.
            window = (await fight.command("resolve_phase", {}))["next"]["waiting_on"]
            assert window["stage"] == "post_reaction_miss"
            assert [r["actor_id"] for r in window["reactions"]] == [fight.players[1]]
            await reload_session(fight)
            stages = []
            for _ in range(6):
                if (await fight.reload()).round_number != 1:
                    break
                waiting = (await fight.command("resolve_phase", {}))["next"]["waiting_on"]
                stages.append(waiting and waiting["stage"])
        assert "post_reaction_miss" not in stages
        assert [(event["roll"], event["success"]) for event in attacks(fight)][:2] == [(18, True), (4, False)]
        assert await hp(fight) == [100, 100]


async def test_dissonant_whisper_refuses_an_automatic_ability(reset_db_pool):
    from acceptance.defensive_reactions_harness import defense_fight
    from acceptance.disruption_reactions_harness import BARD, activate
    from acceptance.test_still_anchors import declare, strike

    async with defense_fight("bard", "still", ally_archetype="cleric") as fight:
        (enemy,) = fight.enemies
        await declare(fight, actor_id=enemy, **strike(fight.players[0], action="Serenity's Touch"))
        window = await open_stage(fight, "pre_roll")
        assert window["action"] == "Serenity's Touch"
        before = await fight.snapshot()
        receipt = await activate(fight, BARD)
        assert receipt.is_error and "only answers enemy attack rolls" in receipt.output
        assert await fight.snapshot() == before
        assert BARD not in {reaction["id"] for reaction in window["reactions"]}
