# proof-family: combat
"""Authored rules exercised by the opportunity strike guards harness."""

import pytest
from acceptance._opportunity_strike_fixtures import MOVER, STRIKE, activate_as, advance_to_departure, participant
from acceptance.combat_harness_helpers import pos
from acceptance.gnasher_harness import GnasherHarness
from acceptance.test_opportunity_strike_guards import coincident_spends_stop_on_fall_and_resume_from_completed_strike
from acceptance.test_opportunity_strike_guards import fight as fight
from acceptance.test_opportunity_strike_guards import mock_combat_agent_factory as mock_combat_agent_factory

from combat_spatial import require_spatial
from combat_structures import add_wall
from encounter_facts import party_victims
from thyra_bramble_wall import GIFT

pytestmark = pytest.mark.pack_acceptance


@pytest.mark.parametrize("fight", ["party"], indirect=True)
@pytest.mark.parametrize(
    "drop",
    [
        False,
    ],
)
async def test_coincident_spends_stop_on_fall_and_resume_from_completed_strike(
    fight: GnasherHarness, drop: bool
) -> None:
    await coincident_spends_stop_on_fall_and_resume_from_completed_strike(fight, drop)


@pytest.mark.parametrize("wall_x,provokes", [(4, False), (12, True)])
async def test_a_bramble_wall_shortens_the_route_before_its_reach_exits(
    fight: GnasherHarness, wall_x: int, provokes: bool, rolls
) -> None:
    warrior, target = fight.players
    state = await fight.reload()
    add_wall(state, "thorns", "Bramble Wall", pos(wall_x, -5), pos(wall_x, 5), kind=GIFT)
    hp = participant(state, MOVER).hp_current
    await fight.persist()
    with rolls({20: [15] if provokes else [], 8: [4] if provokes else [], 6: [3]}):
        result = await advance_to_departure(fight)
        waiting = result["next"]["waiting_on"]
        assert bool(waiting and waiting["stage"] == "movement") is provokes
        struck = 0
        if provokes:
            state = await fight.reload()
            assert require_spatial(state)["positions"][MOVER] == pos(5)
            assert state.held_actions[0]["opportunity_approach"]["endpoint"]["x"] < wall_x
            await activate_as(fight, warrior)
            result = await fight.command("resolve_phase", {})
            (reaction,) = [packet for packet in result["packets"] if packet.get("reaction") == STRIKE]
            struck = reaction["damage"]
            assert reaction["hit"] and struck > 0
        if result["next"]["phase"] != "declaration":
            await fight.drain()
    state = await fight.reload()
    assert wall_x - 1 < require_spatial(state)["positions"][MOVER]["x"] < wall_x
    assert participant(state, MOVER).hp_current == hp - 3 - struck
    assert participant(state, target).hp_current == 100
    assert party_victims(state, MOVER) == []
