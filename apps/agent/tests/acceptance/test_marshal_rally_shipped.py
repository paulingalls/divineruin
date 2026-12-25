# proof-family: combat
"""Shipped content coverage for marshal rally."""

import pytest
from _kismet_marshal_rally_fixtures import bonus
from acceptance.gnasher_harness import GnasherHarness
from acceptance.test_marshal_rally import cast_rally, declare_round, discovered_rally, enter_fight, set_favor
from acceptance.test_marshal_rally import fight as fight
from acceptance.test_still_anchors import mock_combat_agent_factory as mock_combat_agent_factory
from acceptance.test_war_cry import point

pytestmark = pytest.mark.pack_acceptance


async def test_kismet_rally_leaves_moment_to_rally_for_reposition(fight: GnasherHarness) -> None:
    marshal, ally, _ = fight.players
    await set_favor(fight, marshal, "kismet")
    await enter_fight(fight)
    result = await cast_rally(fight)
    assert {r["granted"] for r in result["rally_results"]} == {5}
    assert "rally_grant" not in result
    facts = (await fight.reload()).encounter_facts
    clause = "kismet_moment_to_rally"
    assert facts["rally_pending"] == {} and clause not in facts["once_spent"]
    await declare_round(
        fight,
        {
            "kind": "reposition",
            "actor_id": marshal,
            "target_id": ally,
            "destination": point(5),
            "reshape": [],
        },
    )
    packets = await fight.drain()
    assert [p["rally_grant"] for p in packets if "rally_grant" in p] == [bonus(marshal, ally)]
    facts = (await fight.reload()).encounter_facts
    assert facts["rally_pending"] == {marshal: ally}
    assert facts["once_spent"][clause] == [marshal]


async def test_discovered_rally_pays_focus_and_persists_each_recipient(fight: GnasherHarness) -> None:
    await discovered_rally(fight, "orenthel")
