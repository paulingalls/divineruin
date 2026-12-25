# proof-family: combat
"""A Lucky flip on a stanced warrior's death save keeps the flipped face and draws no fresh die."""

import json

import pytest
from acceptance.gnasher_harness import GnasherHarness
from acceptance.test_iron_stance import attack, declare, place_foe, stance
from acceptance.test_iron_stance import walk as walk
from acceptance.test_martial_core_kit import enter
from acceptance.test_opportunity_strike import participant
from acceptance.test_self_buff_electives import defend
from acceptance.test_still_anchors import mock_combat_agent_factory as mock_combat_agent_factory

from kismet_fate import FATE
from kismet_fate_core import LUCKY

pytestmark = pytest.mark.pack_acceptance


@pytest.mark.parametrize("walk", [("fragment_shade", "greyvale_wilderness_north")], indirect=True)
async def test_lucky_flip_keeps_flipped_death_save(walk: GnasherHarness, rolls) -> None:
    actor, ally = walk.players
    favor = {"patron": "kismet", "level": 40, "max": 100}
    await walk.pool.execute(
        "UPDATE players SET data = data || $2::jsonb WHERE player_id = $1",
        actor,
        json.dumps({"divine_favor": favor, "patron_gifts": {FATE: {"spent": True}}}),
    )
    await enter(walk)
    foe = await place_foe(walk, "hollow_shade")
    state = await walk.reload()
    participant(state, actor).hp_current = 2
    await walk.persist()
    await declare(walk, stance(actor), defend(ally), attack(foe, actor, "Corrosive Touch"))
    with rolls({20: [19], 4: [4]}):
        await walk.drain()
    assert participant(await walk.reload(), actor).is_fallen

    with rolls({20: [1, 1]}):
        offer = (await walk.command("request_death_save", {"player_id": actor}))["fate_offer"]
        assert offer["die"] == 1
        assert [ability["id"] for ability in offer["abilities"]] == [LUCKY]
        saved = await walk.command("activate", {"id": LUCKY, "offer_id": offer["offer_id"]})
    assert saved["roll"] == 20 and saved["revived"]
    after = participant(await walk.reload(), actor)
    assert (after.hp_current, after.is_fallen) == (1, False)
