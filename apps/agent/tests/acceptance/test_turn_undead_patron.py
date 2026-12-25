# proof-family: combat
"""Shipped content coverage for turn undead hollow."""

from unittest.mock import patch

import pytest
from acceptance._capstone_helpers import _d20
from acceptance.test_still_anchors import mock_combat_agent_factory as mock_combat_agent_factory
from acceptance.test_turn_undead_hollow import BONUS, frightened
from acceptance.turn_undead_harness import TurnFight
from acceptance.turn_undead_harness import fight as fight

pytestmark = pytest.mark.pack_acceptance


@pytest.mark.parametrize("archetype", ["cleric", "oracle"])
async def test_valdris_turn_dc_after_reload(fight: TurnFight, archetype: str) -> None:
    await fight.enter({"maw": ("hollow_gnasher", 12), "skeleton": ("undead", 4)}, archetype=archetype, patron="valdris")
    await fight.declare_turn(cast=True)
    declared = fight.sd.combat_state
    assert await fight.reload() is not declared
    with patch("check_resolution.dice_roll", return_value=_d20(13)):
        result = await fight.command("resolve_phase", {})
    cast = fight.cast(result["packets"])
    outcomes = {row["target_id"]: row for row in cast["turn_undead"]}
    assert set(outcomes) == {"maw", "skeleton"}
    for entry in outcomes.values():
        save = entry["save"]
        assert (save["total"], save["dc"], save["success"], entry["outcome"]) == (13, 14, False, "frightened")
    assert cast["turn_undead_dc"] == 14 and cast["turn_undead_dc_bonus"] == BONUS
    await fight.reload()
    for actor_id in outcomes:
        condition = frightened(fight, actor_id)
        assert condition is not None and condition["source"] == fight.caster


async def test_second_recipient_resumes_through_fate(fight: TurnFight) -> None:
    from acceptance.test_architect_entomb import favor

    await fight.enter({"first": ("undead", 4), "second": ("undead", 6)})
    await favor(fight)
    before = await fight.player()
    await fight.declare_turn(cast=True)
    with patch("check_resolution.dice_roll", side_effect=[_d20(2), _d20(3), _d20(20), _d20(18)]):
        first = (await fight.command("resolve_phase", {}))["fate_offer"]
        assert first["roller_id"] == "first"
        next_result = await fight.command(
            "activate", {"id": "kismet_fates_thread", "offer_id": first["offer_id"], "keep": "original"}
        )
        second = next_result["fate_offer"]
        assert second["roller_id"] == "second" and second["die"] == 3
        await fight.reload()
        previous = frightened(fight, "first")
        assert previous is not None and frightened(fight, "second") is None
        args = {"id": "kismet_fates_thread", "offer_id": second["offer_id"]}
        shown = await fight.command("activate", args)
        assert shown["reroll"]["die"] == 20
        resolved = await fight.command("activate", {**args, "keep": "reroll"})
        outcomes = fight.cast(resolved["packets"])["turn_undead"]
        assert [(row["target_id"], row["save"]["roll"], row["outcome"]) for row in outcomes] == [
            ("first", 2, "frightened"),
            ("second", 20, "unaffected"),
        ]
        await fight.reload()
        assert frightened(fight, "first") == previous and frightened(fight, "second") is None
        assert (await fight.player())["focus"]["current"] == before["focus"]["current"] - 3
