import pytest
from _kismet_fate_fixtures import attack, defend
from _kismet_unravel_fixtures import activate, assert_restored, declare_solo, durable, favor, patch_player
from _kismet_unravel_fixtures import fight as fight
from acceptance.test_valdris_party_yield import ability_action
from combat._round_checkpoint_helpers import Fight
from sample_fixtures import published_payloads

import event_types as E

# Requires the shipped kismet_unravel_fate row.
pytestmark = pytest.mark.pack_acceptance


async def test_rewind_restores_wild_shape_and_its_resources(fight: Fight) -> None:
    restorer, pid = fight.ids
    await favor(fight, pid, "thyra")
    await patch_player(fight, pid, **{"class": "druid", "level": 5, "focus": {"current": 10, "max": 10}})
    await fight.start()
    initial = await fight.row()
    checkpoint = initial["round_checkpoints"][0]
    original = next(p for p in initial["participants"] if p["id"] == pid)
    assert "wild_shape" not in original["ability_states"] and original["temp_hp"] == 2
    await declare_solo(fight, {**ability_action(pid, "druid_wild_shape"), "argument_type": "grey_wolf"})
    await fight.finish_round(2)
    second = await durable(fight)
    shifted = next(p for p in second["combat"]["participants"] if p["id"] == pid)
    assert shifted["ability_states"]["wild_shape"]["form_id"] == "grey_wolf" and shifted["ac"] != original["ac"]
    assert [action["name"] for action in shifted["action_pool"]] == ["Bite"]
    assert shifted["deferred_effects"][0]["name"] == "Bite"
    before = checkpoint["players"][pid]["data"]
    after = second["players"][pid]["data"]
    assert after["focus"]["current"] == before["focus"]["current"] - 4
    assert after["stamina"]["current"] == before["stamina"]["current"] - 3

    assert (shifted["temp_hp"], after["temp_hp"]) == (5, 5)

    receipt = await activate(fight)
    assert receipt["round"] == 1 and "wild_shape_ended" not in receipt
    restored = await durable(fight)
    assert restored["players"][pid]["data"]["temp_hp"] == 2
    assert_restored(fight, restored, checkpoint, restorer)
    events = published_payloads(fight.session.room)
    update = next(event for event in reversed(events) if event["type"] == E.COMBAT_UI_UPDATE)
    assert "wildShape" not in next(p for p in update["combatants"] if p["id"] == pid)


async def test_rewind_restores_beast_and_player_pools(fight: Fight, rolls) -> None:
    restorer, pid = fight.ids
    await favor(fight, pid, "thyra")
    await patch_player(fight, pid, **{"class": "druid", "level": 5, "hp": {"current": 30, "max": 30}})
    await fight.start("bandit_ambush")
    await declare_solo(fight, {**ability_action(pid, "druid_wild_shape"), "argument_type": "grey_wolf"})
    await fight.finish_round(2)
    shaped = await fight.row()
    checkpoint = shaped["round_checkpoints"][-1]
    assert checkpoint["round_number"] == 2
    archers = ("bandit_1", "bandit_2", "bandit_3")
    await fight.declare(
        *(attack(archer, pid, "Light Crossbow") for archer in archers),
        *(defend(actor.id) for actor in fight.session.combat_state.participants if actor.id not in archers),
    )
    with rolls({20: [17] * 3, 8: [8, 8, 8]}):
        await fight.finish_round(3)
    landed = await durable(fight)
    player = landed["players"][pid]["data"]
    actor = next(p for p in landed["combat"]["participants"] if p["id"] == pid)
    assert "wild_shape" not in actor["ability_states"]
    assert (actor["hp_current"], actor["temp_hp"]) == (player["hp"]["current"], player["temp_hp"]) == (25, 0)

    receipt = await activate(fight)
    assert receipt["round"] == 2
    assert_restored(fight, await durable(fight), checkpoint, restorer)
    update = next(e for e in reversed(published_payloads(fight.session.room)) if e["type"] == E.COMBAT_UI_UPDATE)
    projected = next(p for p in update["combatants"] if p["id"] == pid)
    assert (projected["wildShape"]["hpCurrent"], projected["hpCurrent"], projected["tempHp"]) == (11, 30, 5)
