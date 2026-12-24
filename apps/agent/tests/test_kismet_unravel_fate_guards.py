from types import SimpleNamespace
from typing import cast
from unittest.mock import patch

import pytest
from _kismet_fate_fixtures import defend, game_tools
from _kismet_unravel_fixtures import (
    GIFT,
    activate,
    adopt_fresh_context,
    adopt_opening,
    advance_round,
    assert_inventory,
    assert_refused,
    assert_restored,
    declare_solo,
    discovered,
    durable,
    favor,
    keep_original,
    opening,
    patch_player,
)
from _kismet_unravel_fixtures import fight as fight
from acceptance.test_departed_member_leaves_fight_guards import leave_unravel_guest
from acceptance.test_martial_core_kit import weapon_attack
from acceptance.test_still_anchors import strike
from acceptance.test_valdris_party_yield import ability_action
from combat._round_checkpoint_helpers import Fight
from livekit import rtc
from livekit.agents.llm import ToolError
from sample_fixtures import published_payloads
from weapon_fixtures import DAGGER

import ability_persistence
import character_spells
import combat_spatial
import event_types as E
from db_mutations_concentration import update_player_concentration
from encounter_roles import EncounterRole
from participant_lifecycle import _setup_party_join
from session_data import CompanionState
from session_hydration import hydrate_patron_ability_session

# Requires the shipped kismet_unravel_fate row.
pytestmark = pytest.mark.pack_acceptance

JOINER_REFUSAL = "Unravel Fate cannot rewind this round. Someone joined the fight after it began."


async def test_fate_hold_and_settled_natural_twenty_block_rewind(fight, rolls) -> None:
    await opening(fight)
    actor = fight.ids[0]
    faller = fight.session.combat_state.get_participant(actor)
    faller.hp_current, faller.is_fallen, faller.death_save_failures = 0, True, 2
    await patch_player(fight, actor, hp={"current": 0, "max": faller.hp_max})
    await fight.write_row(fight.session.combat_state.to_dict())
    with rolls({20: [20]}):
        result = await fight.call("request_death_save", player_id=actor)
        offer = result["fate_offer"]
        assert offer["die"] == 20
        await assert_refused(fight, "partially resolved round")
        settled = await keep_original(fight, offer)
    assert settled["revived"] and fight.session.fate_offer is None
    await fight.reload()
    assert fight.session.combat_state.get_participant(actor).death_save_failures == 0
    await assert_refused(fight, "untouched declaration beat")


async def test_saved_inner_fire_pause_blocks_another_members_rewind(fight, rolls) -> None:
    await opening(fight, 0)
    caster, rewinder = fight.ids
    await favor(fight, rewinder)
    await patch_player(fight, caster, race="draethar")
    await update_player_concentration(caster, "arcane_fly")
    fight.session.member_state(caster).concentration.spell_id = "arcane_fly"
    with rolls({20: [5], 6: [4]}):
        held = await fight.call("activate", id="draethar_inner_fire", actor=caster)
    assert held["fate_offer"]["roller_id"] == caster
    await adopt_fresh_context(fight)
    assert fight.session.fate_offer is None
    await assert_refused(fight, "Finish held work before using Unravel Fate", actor=rewinder)


@pytest.mark.parametrize("burn_before_checkpoint", [False, True], ids=["restore-use", "keep-spent"])
async def test_rewind_restores_inner_fire_use_and_player_resources(fight, rolls, burn_before_checkpoint) -> None:
    caster, rewinder = fight.ids
    await favor(fight, rewinder)
    await patch_player(fight, caster, race="draethar", resonance={"current": 9})
    fight.session.member_state(caster).resonance.current = 9
    await opening(fight, 0)
    key = "draethar_inner_fire"
    if not burn_before_checkpoint:
        await advance_round(fight, 2)
    with rolls({6: [4]}):
        receipt = await fight.call("activate", id=key, actor=caster)
    assert receipt["fire_damage"] == 4
    await advance_round(fight, 2 if burn_before_checkpoint else 3)
    if burn_before_checkpoint:
        await advance_round(fight, 3)
    checkpoint = (await fight.row())["round_checkpoints"][-2]
    await adopt_fresh_context(fight)
    await activate(fight, rewinder)
    restored = await durable(fight)
    player = restored["players"][caster]["data"]
    saved = checkpoint["players"][caster]["data"]
    assert (player["hp"]["current"], player["resonance"]) == (saved["hp"]["current"], saved["resonance"])
    record = (await fight.reload())["ability_records"].get(key)
    if burn_before_checkpoint:
        assert record == {"used_by": [caster]}
        with pytest.raises(ToolError, match="Inner Fire is already spent this encounter"):
            await fight.call("activate", id=key, actor=caster)
    else:
        assert record is None
        with rolls({6: [3]}):
            receipt = await fight.call("activate", id=key, actor=caster)
        assert receipt["fire_damage"] == 3


async def test_rewind_preserves_departed_inner_fire_spend_without_restoring_player(fight, rolls) -> None:
    rewinder, caster = fight.ids
    await patch_player(fight, caster, race="draethar", resonance={"current": 9})
    fight.session.member_state(caster).resonance.current = 9
    await opening(fight, 0)
    key = "draethar_inner_fire"
    with rolls({6: [4]}):
        receipt = await fight.call("activate", id=key, actor=caster)
    assert receipt["fire_damage"] == 4
    await advance_round(fight, 2)
    await advance_round(fight, 3)
    await leave_unravel_guest(fight, caster)
    before = (await durable(fight))["players"][caster]["data"]
    await activate(fight, rewinder)
    restored = await durable(fight)
    assert restored["players"][caster]["data"] == before
    assert restored["combat"]["ability_records"][key] == {"used_by": [caster]}
    assert all(row["id"] != caster for row in restored["combat"]["participants"])


async def test_settled_legendary_action_blocks_rewind_after_reload(fight) -> None:
    await opening(fight)
    boss = fight.session.combat_state.get_participant("gnasher_1")
    boss.role, boss.legendary_actions = EncounterRole.BOSS, 1
    result = await fight.call("consume_legendary_action", boss_id=boss.id, action_id="", target_id="", reshape=[])
    assert result["legendary_actions_remaining"] == 0
    await fight.reload()
    await assert_refused(fight, "untouched declaration beat")
    await advance_round(fight, 4)
    assert (await activate(fight))["round"] == 3


async def test_refused_declaration_leaves_rewind_available(fight) -> None:
    old = await opening(fight)
    actor, guest = fight.ids
    await fight.declare(
        {"kind": "consume", "actor_id": guest, "item_id": "healing_potion_minor", "target_id": actor},
        defend(actor),
        defend("gnasher_1"),
        defend("gnasher_2"),
    )
    potion = ("healing_potion_minor", guest)
    slot = await fight.pool.fetchrow("SELECT * FROM player_inventory WHERE item_id=$1 AND player_id=$2", *potion)
    await fight.pool.execute("DELETE FROM player_inventory WHERE item_id=$1 AND player_id=$2", *potion)
    with pytest.raises(ToolError, match="whole phase"):
        await fight.call("resolve_phase")
    await fight.pool.execute(
        "INSERT INTO player_inventory (player_id,item_id,tainted,data) VALUES ($1,$2,$3,$4)",
        slot["player_id"],
        slot["item_id"],
        slot["tainted"],
        slot["data"],
    )
    reopened = await fight.row()
    assert reopened["beat"] == "declaration" and reopened["pending_declarations"] == {}
    await activate(fight)
    assert_restored(fight, await durable(fight), old["round_checkpoints"][0], actor)


async def join_party(fight: Fight) -> str:
    joiner = await fight.add_player(fight.session.location_id)
    await patch_player(fight, joiner, hp={"current": 3, "max": 20})
    assert fight.lifecycle is not None
    await fight.lifecycle.aclose()
    fight.session.room.remote_participants = {pid: SimpleNamespace(identity=pid) for pid in fight.ids[:-1]}
    fight.lifecycle = _setup_party_join(fight.session.room, fight.session)
    fight.lifecycle._on_connected(cast(rtc.RemoteParticipant, SimpleNamespace(identity=joiner)))
    assert await fight.lifecycle.authorize(joiner) and fight.session.party.contains(joiner)
    assert fight.session.combat_state.get_participant(joiner) is None
    return joiner


@pytest.mark.parametrize("arrival", ["previous", "current"])
async def test_rewind_refuses_even_when_joiner_spent_nothing(fight: Fight, arrival: str) -> None:
    await opening(fight, 2 if arrival == "current" else 1)
    joiner = await join_party(fight)
    await favor(fight, joiner)
    before_turn = (await durable(fight))["players"][joiner]["data"]
    if arrival == "previous":
        await advance_round(fight, 3)

    await fight.reload()
    before = await durable(fight)
    previous, current = before["combat"]["round_checkpoints"]
    assert joiner not in previous["players"] and (joiner in current["players"]) == (arrival == "previous")
    assert fight.session.combat_state.get_participant(joiner) is None
    spent = {key for key in before_turn.keys() | before["players"][joiner]["data"].keys() if key != "resonance"}
    assert all(before["players"][joiner]["data"].get(key) == before_turn.get(key) for key in spent)
    await assert_refused(fight, JOINER_REFUSAL)
    if arrival == "previous":
        assert (await discovered(fight, joiner))["available"]
        await assert_refused(fight, JOINER_REFUSAL, joiner)


@pytest.mark.parametrize("departed", [False, True])
async def test_rewind_with_a_stolen_item_requires_restoring_its_owner(fight: Fight, departed: bool, rolls) -> None:
    restorer, rogue = fight.ids
    await patch_player(fight, rogue, **{"class": "rogue", "level": 4, "equipment": {"main_hand": DAGGER}})
    await ability_persistence.set_elective_equipped(rogue, "rogue_quick_fingers", True, conn=fight.pool)
    item_id = "wolf_fangs"
    with patch("encounter_loot.generate_loot", return_value=[{"item_id": item_id, "quantity": 1}]):
        row = await opening(fight, 1)
    start = row["round_checkpoints"][-1]
    state = fight.session.combat_state
    enemy = "gnasher_1"
    origin = combat_spatial.position(combat_spatial.require_spatial(state), rogue)
    combat_spatial.place(state, enemy, {**origin, "x": origin["x"] + 5})
    (drop,) = next(p["carried_items"] for p in start["combat"]["participants"] if p["id"] == enemy)
    assert drop["item_id"] == item_id

    attack = weapon_attack(rogue, enemy, "quick_fingers", weapon=DAGGER["name"])
    await declare_solo(fight, {**attack, "quick_fingers_mode": "steal"})
    with rolls({20: [19, 19], 8: [1], 6: [1]}):
        result = await fight.call("resolve_phase")
        for _ in range(2):
            result = await keep_original(fight, result["fate_offer"])
        await fight.finish_round(3)
    (receipt,) = [packet["quick_fingers"] for packet in result["packets"] if packet.get("quick_fingers")]
    assert receipt["success"] and receipt["stolen"]["item_id"] == item_id

    await fight.reload()
    stolen = {
        "item_id": item_id,
        "tainted": drop["tainted"],
        "stolen_from": "",
        "data": {"equipped": False, "quantity": 1},
    }
    original_inventory = start["players"][rogue]["inventory"]
    stolen_inventory = sorted([*original_inventory, stolen], key=lambda slot: slot["item_id"])
    if departed:
        await leave_unravel_guest(fight, rogue)
        await fight.reload()
    changed = await durable(fight)
    assert_inventory(changed, rogue, stolen_inventory)
    assert not fight.session.combat_state.get_participant(enemy).carried_items
    if departed:
        await assert_refused(fight, "enemy pockets changed")
    else:
        room = fight.session.room
        event_count = len(published_payloads(room))
        await activate(fight, restorer)
        committed = await durable(fight)
        assert_restored(fight, committed, start, restorer)
        assert await fight.reload() == committed["combat"]
        (event,) = [
            event
            for event in published_payloads(room)[event_count:]
            if event["type"] == E.INVENTORY_UPDATED and event["player_id"] == rogue
        ]
        revision = committed["players"][rogue]["inventory_revision"]
        assert int(event["inventory_revision"]) == revision > changed["players"][rogue]["inventory_revision"]


async def test_two_followers_cannot_rewind_twice_without_replay_and_keep_both_spends(fight) -> None:
    first, second = fight.ids
    await favor(fight, second)
    fight.session.companion = CompanionState(id="companion_kael", name="Kael")
    await hydrate_patron_ability_session(fight.session, first, conn=fight.pool)
    row = await opening(fight)
    await fight.write_row({**row, "round_opening_settled": False})
    await adopt_fresh_context(fight, same_session=True)
    fight.session.member_state(first).weapon_used = True
    assert (await activate(fight, first))["round"] == 2
    assert_restored(fight, await durable(fight), row["round_checkpoints"][0], first)
    await hydrate_patron_ability_session(fight.session, first, conn=fight.pool)
    assert (await discovered(fight, first))["spent"]
    await assert_refused(fight, "no restorable checkpoint", second)

    await advance_round(fight, 3)
    state = fight.session.combat_state
    point = state.round_checkpoints[0]["players"][first]
    assert point["data"]["patron_gifts"][GIFT]["spent"]
    assert not point["session_flags"]["weapon_used"]
    point["data"].pop("temp_hp")
    point["data"].pop("flags", None)
    await patch_player(fight, first, temp_hp=4, flags={"met_oracle": True, "concealed": True})
    await adopt_opening(fight)
    fight.session.member_state(first).weapon_used = True
    await activate(fight, second)
    players = (await durable(fight))["players"]
    assert all(players[pid]["data"]["patron_gifts"][GIFT]["spent"] for pid in (first, second))
    assert "temp_hp" not in players[first]["data"]
    assert players[first]["data"]["flags"] == {"met_oracle": True}
    assert not fight.session.member_state(first).weapon_used

    await advance_round(fight, 3)
    await adopt_fresh_context(fight)
    assert (await discovered(fight, first))["spent"]
    for pid in (first, second):
        await hydrate_patron_ability_session(fight.session, pid, conn=fight.pool)
    assert (await discovered(fight, first))["available"]
    await activate(fight, second)
    assert (await discovered(fight, second))["spent"]
    assert (await discovered(fight, first))["available"]


async def test_unravel_restores_bless_casters_and_saved_conditions(fight: Fight) -> None:
    from activate_tools import activate as cast
    from combat_end import end_combat

    recipient, caster = fight.ids
    for spell in ("divine_bless", "arcane_detect_magic"):
        await character_spells.record_learned(caster, spell, "discovery", conn=fight.pool)
    await fight.invoke(
        game_tools(fight.session, cast), "activate", actor=caster, id="divine_bless", target_id=recipient
    )
    await fight.start()
    before = await durable(fight)
    saved_conditions = before["players"][recipient]["data"]["conditions"]
    assert saved_conditions[0]["sustaining_caster_ids"] == [caster]

    await declare_solo(fight, ability_action(caster, "arcane_detect_magic"))
    await fight.finish_round(2)
    released = await durable(fight)
    assert released["players"][caster]["data"]["concentration"]["spell_id"] == "arcane_detect_magic"
    assert released["players"][recipient]["data"]["conditions"] == saved_conditions
    assert fight.session.combat_state.get_participant(recipient).conditions == []

    assert (await activate(fight))["round"] == 1
    restored = await durable(fight)
    assert restored["players"][caster]["data"]["concentration"]["spell_id"] == "divine_bless"
    assert restored["players"][recipient]["data"]["conditions"] == saved_conditions
    assert fight.session.combat_state.get_participant(recipient).conditions == saved_conditions
    await fight.invoke(game_tools(fight.session, end_combat), "end_combat", outcome="fled")
    assert (await durable(fight))["players"][recipient]["data"]["conditions"] == []


@pytest.mark.parametrize(
    ("spell", "archetype", "stage", "cost", "flag"),
    [
        ("arcane_shield_spell", "artificer", "pre_roll", 1, "shield_spell_active"),
        ("primal_bark_skin", "beastmaster", "post_roll", 2, "bark_skin_active"),
    ],
)
async def test_catalog_reaction_rewinds_resources_and_defense(fight: Fight, spell, archetype, stage, cost, flag, rolls):
    restorer, caster = fight.ids
    await patch_player(fight, caster, **{"class": archetype})
    await character_spells.record_learned(caster, spell, "discovery", conn=fight.pool)
    await fight.start()
    state = fight.session.combat_state
    enemy = state.get_participant("gnasher_1")
    target = state.get_participant(caster)
    assert spell in target.reaction_ids
    target.ac = 16
    enemy.initiative = 40
    state.initiative_order.remove(enemy.id)
    state.initiative_order.insert(0, enemy.id)
    state.terrain = "forest"
    position = state.spatial["positions"][caster]
    state.spatial["positions"][enemy.id] = {**position, "x": position["x"] + 5}
    start = state.round_checkpoints[-1]
    before = start["players"][caster]["data"]
    await fight.write_row(state.to_dict())
    await fight.declare({"actor_id": enemy.id, **strike(caster, action="Claw")})
    claw = next(action for action in enemy.action_pool if action["name"] == "Claw")
    face = target.ac - claw["to_hit"] - enemy.attack_mod
    faces = [4, face + 5] if stage == "pre_roll" else [face, 4]
    with rolls({20: faces, 4: [2]}):
        result = {}
        window = None
        for _ in range(5):
            if offer := result.get("fate_offer"):
                result = await keep_original(fight, offer)
            else:
                result = await fight.call("resolve_phase")
            if window := result["next"]["waiting_on"]:
                break
        assert window is not None and window["stage"] == stage, (result["packets"], result["next"])
        (offered,) = [r["id"] for r in window["reactions"] if r["actor_id"] == caster]
        assert offered == spell
        result = await fight.call("activate", actor=caster, id=offered)
        generated = result["resonance_generated"]
        assert generated > 0
        spent = await durable(fight)
        assert spent["combat"]["reactions_available"][caster]["ability_id"] == spell
        data = spent["players"][caster]["data"]
        assert data["focus"]["current"] == before["focus"]["current"] - cost
        assert data["resonance"]["current"] == before["resonance"]["current"] + generated
        assert fight.session.member_state(caster).resonance.current == data["resonance"]["current"]
        result = await fight.call("resolve_phase")
        packets = result["packets"]
        if offer := result.get("fate_offer"):
            resumed = await keep_original(fight, offer)
            packets += resumed["packets"]
        (defense,) = [packet for packet in packets if packet.get("ability_id") == spell]
        assert defense["mechanical_effect"] == ("target_ac_bonus" if stage == "pre_roll" else "round_ac_bonus")
        if stage == "pre_roll":
            assert getattr(fight.session.combat_state.get_participant(target.id), flag)
        await fight.finish_round(start["round_number"] + 1)
    await activate(fight, restorer)
    await fight.reload()
    assert_restored(fight, await durable(fight), start, restorer)


@pytest.mark.parametrize("departed", [False, True])
async def test_rally_rewind_keeps_player_row_and_participant_pool_together(fight: Fight, departed: bool) -> None:
    from acceptance.test_marshal_rally import rally
    from acceptance.test_war_cry import point
    from voice_condition_fixtures import participant

    import combat_spatial

    marshal, ally = fight.ids
    fight.session.companion = CompanionState(id="companion_kael", name="Kael")
    await patch_player(
        fight,
        marshal,
        **{
            "class": "marshal",
            "level": 3,
            "attributes": {"charisma": 14},
            "focus": {"current": 10, "max": 10},
        },
    )
    await patch_player(fight, ally, temp_hp=2)
    await fight.start()
    state = fight.session.combat_state
    companion = participant(state, "companion_kael")
    companion.temp_hp = 2
    for pid in (marshal, ally, companion.id):
        combat_spatial.place(state, pid, point(0))
    await advance_round(fight, 2)

    async def cast() -> None:
        await declare_solo(fight, rally(marshal))
        await fight.finish_round(3)

    async def assert_pools(player_pool: int, companion_pool: int, *, ally_left: bool = False) -> None:
        saved = await durable(fight)
        assert saved["players"][ally]["data"]["temp_hp"] == player_pool
        amounts = {p["id"]: p["temp_hp"] for p in saved["combat"]["participants"]}
        assert amounts[companion.id] == companion_pool
        ally_in_combat = fight.session.combat_state.get_participant(ally)
        if ally_left:
            assert ally not in amounts and ally_in_combat is None
        else:
            assert amounts[ally] == ally_in_combat.temp_hp == player_pool
        assert participant(fight.session.combat_state, companion.id).temp_hp == companion_pool

    await assert_pools(2, 2)
    await cast()
    await assert_pools(5, 5)
    await fight.reload()
    if departed:
        await leave_unravel_guest(fight, ally)
    assert (await activate(fight))["round"] == 2
    await assert_pools(5 if departed else 2, 2, ally_left=departed)
    if not departed:
        await cast()
        await assert_pools(5, 5)


async def test_rewind_does_not_restore_departed_shifter(fight: Fight, rolls) -> None:
    _, guest = fight.ids
    await favor(fight, guest, "thyra")
    await patch_player(fight, guest, **{"class": "druid", "level": 5})
    await fight.start("bandit_ambush")
    await declare_solo(fight, {**ability_action(guest, "druid_wild_shape"), "argument_type": "grey_wolf"})
    await fight.finish_round(2)
    checkpoint = (await fight.row())["round_checkpoints"][-1]
    form = next(p for p in checkpoint["combat"]["participants"] if p["id"] == guest)
    assert form["ability_states"]["wild_shape"]["hp_current"] == 11
    # Spend some of the guest's pools after the checkpoint through a real attack.
    await declare_solo(fight, weapon_attack("bandit_1", guest, "", weapon="Light Crossbow"))
    with rolls({20: 17, 8: 8}):
        await fight.finish_round(3)
    await leave_unravel_guest(fight, guest)
    before = (await durable(fight))["players"][guest]["data"]
    assert before["temp_hp"] < form["temp_hp"]
    receipt = await activate(fight)
    after = await durable(fight)
    assert all(p["id"] != guest for p in after["combat"]["participants"])
    assert fight.session.combat_state.get_participant(guest) is None
    assert (after["players"][guest]["data"]["hp"], after["players"][guest]["data"]["temp_hp"]) == (
        before["hp"],
        before["temp_hp"],
    )
    update = next(e for e in reversed(published_payloads(fight.session.room)) if e["type"] == E.COMBAT_UI_UPDATE)
    assert all(p["id"] != guest for p in update["combatants"])
    assert "wild_shape_ended" not in receipt
