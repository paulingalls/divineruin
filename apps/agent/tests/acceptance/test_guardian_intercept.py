# proof-family: combat
from collections.abc import AsyncIterator

import pytest
from acceptance._guardian_intercept_fixtures import (
    ARMOR,
    SHIELD,
    SHIELD_ITEM,
    SPELL,
    activate,
    blows,
    intercept_fight,
    opening,
)
from acceptance._guardian_intercept_fixtures import BANDIT as BANDIT
from acceptance._guardian_intercept_fixtures import INTERCEPT as INTERCEPT
from acceptance._guardian_intercept_fixtures import SWORD as SWORD
from acceptance._guardian_intercept_fixtures import pools as pools
from acceptance._guardian_intercept_fixtures import tool_receipt as tool_receipt
from acceptance.gnasher_harness import GnasherHarness
from acceptance.test_opportunity_strike import participant, stamina
from acceptance.test_slippery_restrain import mock_combat_agent_factory as mock_combat_agent_factory

import db_mutations_concentration
import db_queries


@pytest.fixture
async def fight(
    reset_db_pool: str, scenario: str, request: pytest.FixtureRequest, rolls
) -> AsyncIterator[GnasherHarness]:
    async with intercept_fight(scenario, rolls, immediate=getattr(request, "param", False)) as harness:
        yield harness


@pytest.mark.parametrize(
    "scenario, intercept, fight",
    [
        pytest.param(scenario, intercept, False, id=f"{scenario}-{'intercept' if intercept else 'baseline'}")
        for scenario in ("plain", "resistance", "temp", "grapple", "condition", "critical", "prepared", "followup")
        for intercept in ((True,) if scenario == "followup" else (False, True))
    ]
    + [pytest.param(scenario, True, True, id=f"{scenario}-immediate") for scenario in ("critical", "prepared")],
    indirect=["fight"],
)
async def test_hit(fight: GnasherHarness, scenario: str, intercept: bool) -> None:
    guardian, ally, _ = fight.players
    before = await pools(fight)
    start = await stamina(guardian)
    window = await opening(fight)
    if intercept:
        assert any(r["id"] == INTERCEPT for r in window["reactions"])
        receipt = await activate(fight, guardian)
        assert not receipt.is_error, receipt.output
        state = await fight.reload()
        assert state.reactions_available[guardian]["window_id"] == window["window_id"]
    assert await stamina(guardian) == start - (3 if intercept else 0)
    packets = await fight.drain()
    (guardian_hp, guardian_temp), (ally_hp, ally_temp), other_pool = await pools(fight)
    damage = 14 if scenario == "critical" else 7
    if scenario == "resistance" and intercept:
        damage = 3
    absorbed = 5 if scenario == "temp" and intercept else 0
    assert (guardian_hp, guardian_temp) == (
        before[0][0] - (damage - absorbed if intercept else 0),
        before[0][1] - absorbed,
    )
    assert (ally_hp, ally_temp) == (before[1][0] - (damage if not intercept or scenario == "followup" else 0), 0)
    assert other_pool == before[2]
    blow, *later = blows(packets)
    assert blow["damage"] == damage and not blow["target_fallen"]
    if intercept:
        assert (blow["target_id"], blow["damage_target_id"]) == (ally, guardian)
        assert [p["actor_id"] for p in packets if p.get("mechanical_effect") == "damage_intercepted"] == [guardian]
    if scenario == "followup":
        (second,) = later
        assert second["damage"] == 7 and "damage_target_id" not in second
    if scenario == "critical":
        assert blow["critical"] and blow["critical_save"]["success"] is False
    if scenario in ("grapple", "condition", "critical", "prepared"):
        state = await fight.reload()
        condition = {"grapple": "grappled", "condition": "frightened", "critical": "hollowed", "prepared": "poisoned"}[
            scenario
        ]
        source = BANDIT if scenario == "grapple" else SWORD
        assert blow["condition_inflicted"] == condition
        assert any(c["type"] == condition and c["source"] == source for c in participant(state, ally).conditions)
        assert all(c["type"] != condition for c in participant(state, guardian).conditions)


async def wear(actor: str) -> dict[str, int]:
    return {i["id"]: i["slot_info"]["current_hits"] for i in await db_queries.get_player_inventory(actor)}


@pytest.mark.parametrize("scenario", ["shield"])
async def test_spent_shield_wears_its_owner(fight: GnasherHarness) -> None:
    guardian, ally, _ = fight.players
    window = await opening(fight)
    assert {INTERCEPT, SHIELD} <= {r["id"] for r in window["reactions"]}
    for actor, ability in ((ally, SHIELD), (guardian, INTERCEPT)):
        receipt = await tool_receipt(fight, actor, "activate", {"id": ability})
        assert not receipt.is_error, receipt.output
    packets = await fight.drain()
    assert await wear(ally) == {SHIELD_ITEM: 24, ARMOR: 25}
    assert await wear(guardian) == {SHIELD_ITEM: 25, ARMOR: 24}
    (blow,) = blows(packets)
    assert blow["damage_target_id"] == guardian
    effects = [p["mechanical_effect"] for p in packets if p["actor_id"] == ally and p.get("ability_id") == SHIELD]
    assert effects == ["shield_durability"]


@pytest.mark.parametrize("scenario", ["concentration"])
async def test_intercepted_hit_tests_guardian_concentration(fight: GnasherHarness) -> None:
    guardian, ally, _ = fight.players
    await opening(fight)
    assert not (await activate(fight, guardian)).is_error
    await fight.drain()
    held = db_mutations_concentration.read_player_concentration
    assert await held(guardian, conn=fight.pool) == {"spell_id": None}
    assert fight.sd.combat_state is not None
    combat_id = fight.sd.combat_state.combat_id
    carried = {"spell_id": SPELL, "elapsed_seconds": 0, "combat_id": combat_id, "started_round": 1}
    assert await held(ally, conn=fight.pool) == carried
