# proof-family: combat
"""Movement settlement and continuation checks through registered tools."""

import pytest
from acceptance.combat_harness_helpers import pos
from acceptance.defensive_reactions_harness import (
    declare_attacks,
    defense_fight,
    reaction_packet,
    reload_session,
)
from acceptance.disruption_reactions_harness import open_stage
from acceptance.test_guardian_intercept import tool_receipt
from acceptance.test_opportunity_strike import STRIKE, participant
from acceptance.test_slippery_restrain import mock_combat_agent_factory as mock_combat_agent_factory
from acceptance.test_spell_natures_grasp import GRASP

from combat_spatial import require_spatial


@pytest.mark.parametrize("cast_grasp", [False, True], ids=["decline", "resist"])
async def test_grasp_and_strike_answer_distinct_windows(reset_db_pool, cast_grasp, rolls):
    async with defense_fight("druid", ally_archetype="warrior", library=((0, GRASP),)) as fight:
        target, warrior = fight.players
        mover = fight.enemies[0]
        state = await fight.reload()
        require_spatial(state)["positions"].update({mover: pos(5), warrior: pos(5, 3), target: pos(25)})
        await fight.persist()
        before_hp = participant(state, mover).hp_current
        await declare_attacks(fight, target, mover)
        with rolls({20: [18] * (3 if cast_grasp else 2), 6: 4, 8: 4, 10: 4}):
            start = await open_stage(fight, "movement")
            assert {r["id"] for r in start["reactions"]} == {GRASP}
            if cast_grasp:
                await fight.command("activate", {"id": GRASP})
            result = await fight.command("resolve_phase", {})
            exit_window = result["next"]["waiting_on"]
            assert exit_window["window_id"] != start["window_id"]
            assert {r["id"] for r in exit_window["reactions"]} == {STRIKE}
            if cast_grasp:
                assert reaction_packet(result["packets"], GRASP)["save"]["success"]
            await reload_session(fight)
            receipt = await tool_receipt(fight, warrior, "activate", {"id": STRIKE})
            assert not receipt.is_error, receipt.output
            packets = await fight.drain()
        (hit,) = [p for p in packets if p.get("reaction") == STRIKE]
        state = await fight.reload()
        assert hit["window_id"] == exit_window["window_id"] and hit["hit"] and hit["damage"] > 0
        assert participant(state, mover).hp_current == before_hp - hit["damage"]
        assert require_spatial(state)["positions"][mover] == pos(20)
        assert all(p.get("ability_id") != GRASP for p in packets)
