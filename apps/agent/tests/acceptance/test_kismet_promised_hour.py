# proof-family: magic
"""Promised Hour saves through registered combat tools."""

import pytest
from _kismet_marshal_rally_fixtures import bonus, pending, save_action
from _patron_engine_fixtures import configure
from _unbound_path_fixtures import world as world
from acceptance._promised_hour_fixtures import manual_save, oath_record, promised_fight, select_oath, wrap
from acceptance.test_paladin_oath_swear import timed
from acceptance.test_valdris_oath_breach import dev_db_pool as dev_db_pool
from test_encounter_facts_damage import GOBLIN, goblin_strike
from test_kismet_fate_sprint_saves import _keep, _reloaded, _reroll
from voice_condition_fixtures import participant

from conditions import apply_condition
from db_mutations_concentration import update_player_concentration

# Exercises Kismet's authored Promised Hour oath benefit.
pytestmark = pytest.mark.pack_acceptance


async def promised_hour(world) -> None:
    async with promised_fight(world) as f:
        before = await manual_save(f, world.rolls)
        assert (before["total"], before["outcome"]) == (9, "failure")
        oath = await select_oath(f)
        await f.round(roll_scope=world.rolls({}))
        await f.reload()
        save = await manual_save(f, world.rolls)
        assert (save["total"], save["outcome"]) == (10, "success")
        assert save["oath_timed"]["oath_id"] == oath["oath_id"]
        assert save["oath_timed"]["name"] == "Promised Hour"
        assert (save["combat_id"], save["round_number"]) == (f.combat_id, 3)


SCENARIOS = {"kismet_promised_hour": ("oath_timed:prepare_save", promised_hour, [()])}


@pytest.mark.parametrize("kind", ["damage_save", "concentration"])
async def test_automatic_effect_save(world, kind) -> None:
    async with promised_fight(world, ally_hp=20) as f:
        oath = await select_oath(f)
        await f.round(roll_scope=world.rolls({}))
        if kind == "concentration":
            f.session.member_state(f.hero).concentration.spell_id = "divine_bless"
            await update_player_concentration(f.hero, "divine_bless")
            packets = await f.round(goblin_strike(GOBLIN, f.hero), roll_scope=world.rolls({20: [19, 9], 6: [5]}))
            receipt = next(packet["concentration_save"] for packet in packets if "concentration_save" in packet)
            assert {key: value for key, value in receipt.items() if key != "oath_timed"} == {
                "roll": 9,
                "total": 10,
                "dc": 10,
                "success": True,
                "combat_id": f.combat_id,
                "round_number": 3,
            }
            assert receipt["oath_timed"]["modifier"] == 1
            assert f.session.member_state(f.hero).concentration.spell_id == "divine_bless"
        else:
            packets = await f.round(save_action(f, f.hero), roll_scope=world.rolls({20: [10], 4: [4]}))
            receipt = next(packet for packet in packets if packet.get("actor_id") == GOBLIN)
            assert (receipt["save_total"], receipt["save_success"], receipt["damage"]) == (11, True, 2)
            assert participant(await f.reload(), f.hero).hp_current == 98
        assert receipt["oath_timed"]["oath_id"] == oath["oath_id"]
        assert receipt["round_number"] == 3


@pytest.mark.parametrize("held", [False, True])
async def test_final_round_clearing_save(world, held: bool) -> None:
    async with promised_fight(world) as f:
        oath = await select_oath(f, objective="keep_ally_standing", target=f.ally)
        await f.round(roll_scope=world.rolls({}))
        state = f.session.combat_state
        hero = participant(state, f.hero)
        hero.conditions = apply_condition([], "frightened", source=GOBLIN, duration=3)
        if held:
            hero.conditions = apply_condition(hero.conditions, "paralyzed", source=GOBLIN, duration=3)
            pending(state, f.hero, f.ally)
            await configure(world, "kismet", "paladin", patron_gifts={"kismet_fates_thread": {"spent": True}})
        await f.declare()
        await f.call("resolve_phase")
        result = await wrap(f, world.rolls, {20: [9, 20]}) if held else await wrap(f, world.rolls, {20: [9]})
        if held:
            assert result["fate_offer"]["die"] == 20
            assert (await oath_record(f))["status"] == "active"
            fresh, call = await _reloaded(f.session, f.combat_id, f.hero)
            await configure(
                world,
                "kismet",
                "paladin",
                patron_gifts={"kismet_fates_thread": {"spent": True}, "kismet_lucky": {"spent": True}},
            )
            with world.rolls({}):
                result = await call("resolve_phase")
            assert fresh.combat_state.round_number == 4
        saves = result["oath_saves"]
        assert len(saves) == (2 if held else 1)
        if held:
            assert result["rally_saves"] == [saves[0]]
            assert saves[0]["rally_bonuses"] == [bonus(f.ally, f.hero)]
            assert "rally_bonuses" not in saves[1]
        else:
            assert "rally_saves" not in result
        assert [(save["condition"], save["roll"], save["total"]) for save in saves] == (
            [("frightened", 9, 11), ("paralyzed", 20, 21)] if held else [("frightened", 9, 10)]
        )
        for save in saves:
            assert (save["actor_id"], save["round_number"], save["dc"], save["success"]) == (f.hero, 3, 10, True)
            assert save["oath_timed"]["oath_id"] == oath["oath_id"]
        [change] = result["oath_changes"]
        assert (change["new_status"], change["round_number"]) == ("fulfilled", 3)
        assert not participant(await f.reload(), f.hero).conditions


async def test_death_save_stacks_with_marshal(world) -> None:
    async with promised_fight(world) as f:
        await configure(world, "mortaen", "marshal", index=1)
        state = f.session.combat_state
        participant(state, f.ally).archetype_id = "marshal"
        await select_oath(f)
        await f.round(roll_scope=world.rolls({}))
        state = f.session.combat_state
        participant(state, f.hero).hp_current = 4
        boss = participant(state, GOBLIN)
        boss.legendary = {"points": 1, "actions": [{"id": "Scimitar", "kind": "attack", "cost": 1}]}
        boss.legendary_actions = 1
        with world.rolls({20: [19], 6: [5]}):
            blow = await f.call(
                "consume_legendary_action", boss_id=GOBLIN, action_id="Scimitar", target_id=f.hero, reshape=[]
            )
        assert blow["round"] == 3
        assert participant(await f.reload(), f.hero).is_fallen
        with world.rolls({20: [9]}):
            save = await f.call("request_death_save", player_id=f.hero)
        assert (save["total"], save["total_successes"], save["synergy_bonus"]) == (11, 1, 1)
        assert (save["round_number"], save["oath_timed"]["modifier"]) == (3, 1)


@pytest.mark.parametrize("choice", ["keep", "reroll", "lucky"])
async def test_prepared_save_stacks_once(world, choice: str) -> None:
    async with promised_fight(world) as f:
        oath = await select_oath(f)
        await f.round(roll_scope=world.rolls({}))
        gifts = {"kismet_fates_thread": {"spent": choice == "lucky"}, "kismet_lucky": {"spent": choice != "lucky"}}
        await configure(world, "kismet", "paladin", patron_gifts=gifts)
        pending(f.session.combat_state, f.hero, f.ally)
        offer = (await manual_save(f, world.rolls, 1 if choice == "lucky" else 8))["fate_offer"]
        if choice == "keep":
            save = await _keep(f.call, offer)
            face = 8
        elif choice == "reroll":
            with world.rolls({20: [9]}):
                save = await _reroll(f.call, offer)
            face = 9
        else:
            save = await f.call("activate", id="kismet_lucky", offer_id=offer["offer_id"])
            face = 20
        assert (save["roll"], save["total"], save["modifier"]) == (face, face + 2, 2)
        assert save["oath_timed"]["oath_id"] == oath["oath_id"]
        assert not f.session.combat_state.encounter_facts["rally_pending"]


async def test_pending_save_settles_before_registration(world) -> None:
    async with promised_fight(world) as f:
        offer = (await f.call("query_info", kind="combat"))["oath_choice"]
        await configure(world, "kismet", "paladin", patron_gifts={})
        assert (await manual_save(f, world.rolls))["fate_offer"]["offer_id"]
        selection = await f.call("select", **timed(offer, target=GOBLIN))
        assert selection["settled_fate"]["total"] == 9
        assert selection["oath_id"] == (await oath_record(f))["id"]
        await configure(
            world,
            "kismet",
            "paladin",
            patron_gifts={"kismet_fates_thread": {"spent": True}, "kismet_lucky": {"spent": True}},
        )
        assert (await manual_save(f, world.rolls))["total"] == 10
