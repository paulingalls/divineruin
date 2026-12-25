# proof-family: combat
from collections.abc import AsyncIterator

import pytest
from acceptance._guardian_intercept_fixtures import activate, intercept_fight, pools
from acceptance._opportunity_strike_fixtures import participant, stamina
from acceptance.combat_harness_helpers import mock_combat_agent_factory as mock_combat_agent_factory
from acceptance.gnasher_harness import GnasherHarness

from thyra_bramble_wall import GIFT

pytestmark = pytest.mark.pack_acceptance
WALL = "bramble_wall"


@pytest.fixture
async def fight(reset_db_pool: str, scenario: str, rolls) -> AsyncIterator[GnasherHarness]:
    async with intercept_fight(scenario, rolls, wall=(WALL, "Bramble Wall", GIFT)) as harness:
        yield harness


@pytest.mark.parametrize("scenario", ["structure"])
async def test_a_struck_wall_is_not_an_ally(fight: GnasherHarness) -> None:
    guardian = fight.players[0]
    before = await pools(fight)
    wall_hp = participant(await fight.reload(), WALL).hp_current
    start = await stamina(guardian)
    await fight.command("resolve_phase", {})
    result = await fight.command("resolve_phase", {})
    window = result["next"]["waiting_on"]
    if window is not None:
        await activate(fight, guardian)
    assert await stamina(guardian) == start
    if result["next"]["phase"] != "declaration":
        await fight.drain()
    assert await pools(fight) == before
    assert participant(await fight.reload(), WALL).hp_current == wall_hp - 7
    assert window is None
