# proof-family: combat
"""Shipped content coverage for departed member leaves fight guards."""

import json
from copy import deepcopy
from types import SimpleNamespace
from typing import cast
from unittest.mock import patch

import pytest
from _kindra_hearthfire_fixtures import GIFT as HEARTHFIRE
from _kindra_hearthfire_fixtures import move
from _kismet_fate_fixtures import defend, game_tools
from _kismet_fate_skills_fixtures import SKILL
from _kismet_unravel_fixtures import activate, declare_solo, opening, patch_player
from _kismet_unravel_fixtures import unravel as unravel
from acceptance import test_departed_member_leaves_fight as departure
from acceptance._capstone_helpers import _d20
from acceptance._spell_hostile_condition_helpers import dev_db_pool as dev_db_pool
from acceptance.defensive_reactions_harness import (
    declare_attacks,
    defense_fight,
    player_row,
    reload_session,
)
from acceptance.disruption_reactions_harness import DOUBT, open_stage
from acceptance.test_architect_fight import pos
from acceptance.test_architect_terrain import set_favor
from acceptance.test_departed_member_leaves_fight import GUEST, PRIMARY, THIRD, Row, Run, depart_guest, run_row, team
from acceptance.test_departed_member_leaves_fight_guards import (
    architect_with_rogue,
    counterattack,
    disruption,
    entomb,
    entomb_landed,
    leave_unravel_guest,
    no_departed_disruption,
    original_attack,
    pause_second_doubt,
    riposte,
    settled_doubt,
    survivor_saved,
    wrap_save,
)
from acceptance.test_guardian_intercept import tool_receipt
from acceptance.test_martial_core_kit import weapon_attack
from acceptance.test_paladin_oath_swear import patch_player as patch_player_record
from acceptance.test_slippery_restrain import mock_combat_agent_factory as mock_combat_agent_factory
from acceptance.test_spell_natures_grasp import GRASP
from combat._round_checkpoint_helpers import Fight
from livekit import rtc
from test_kindra_gift import _live_party

import db_mutations
from check_tools import check
from combat_ability_save import player_ability_dc
from combat_spatial import require_spatial
from db_mutations_concentration import update_player_concentration
from participant_lifecycle import _setup_party_join
from query_tools import query_info

pytestmark = pytest.mark.pack_acceptance


async def test_departure_and_rejoin_survive_rewind_at_an_untouched_opening(unravel: Fight) -> None:
    host, guest = unravel.ids
    await opening(unravel, 0)
    original = deepcopy(unravel.session.combat_state.round_checkpoints[-1]["players"])
    await patch_player(unravel, host, focus={"current": 2, "max": 10})
    await patch_player(unravel, guest, hp={"current": 7, "max": 20})
    await unravel.declare()
    await unravel.finish_round(2)
    await leave_unravel_guest(unravel, guest)
    assert unravel.lifecycle is not None
    await unravel.lifecycle.aclose()
    unravel.session.room.remote_participants = {host: SimpleNamespace(identity=host)}
    unravel.lifecycle = _setup_party_join(unravel.session.room, unravel.session)
    unravel.lifecycle._on_connected(cast(rtc.RemoteParticipant, SimpleNamespace(identity=guest)))
    assert await unravel.lifecycle.authorize(guest) and unravel.session.party.contains(guest)
    await patch_player(unravel, guest, hp={"current": 6, "max": 20})
    before = await player_row(guest)
    await activate(unravel)
    assert (await unravel.reload())["round_number"] == 1
    departure.assert_departed(unravel.session.combat_state, guest)
    assert (await player_row(host))["focus"] == original[host]["data"]["focus"]
    assert await player_row(guest) == before
    await unravel.declare()
    await unravel.finish_round(2)
    departure.assert_departed(unravel.session.combat_state, guest)
    saved = await player_row(guest)
    assert (saved["hp"], saved.get("conditions")) == (before["hp"], before.get("conditions"))


async def test_departure_of_a_late_joiner_leaves_the_fight_untouched(unravel: Fight) -> None:
    before = await opening(unravel, 0)
    joiner = await unravel.join()
    assert unravel.lifecycle is not None
    await unravel.lifecycle.aclose()
    unravel.lifecycle = _live_party(unravel.session, *unravel.ids)
    assert unravel.session.party.contains(joiner)
    assert unravel.session.combat_state.get_participant(joiner) is None
    await leave_unravel_guest(unravel, joiner)
    assert not unravel.session.party.contains(joiner)
    assert await unravel.reload() == before


async def test_noncombat_departure_keeps_the_fate_cancellation_receipt(unravel: Fight) -> None:
    _, guest = unravel.ids
    spell = "arcane_haste"
    await update_player_concentration(guest, spell, conn=unravel.pool)
    unravel.session.member_state(guest).concentration.spell_id = spell
    call = game_tools(unravel.session, check, query_info)
    with patch("check_resolution.dice_roll", return_value=_d20(20)):
        held = await unravel.invoke(call, "check", actor=guest, roll=SKILL)
    assert held["fate_offer"]["roller_id"] == guest
    await leave_unravel_guest(unravel, guest)
    query = await unravel.invoke(call, "query_info", kind="inventory")
    assert query["settled_fate"]["outcome"] == "cancelled"


@pytest.mark.parametrize("ids", ["x", [1], [" "], ["guest", "guest"]], ids=["shape", "type", "blank", "duplicate"])
async def test_reload_refuses_invalid_departure_ids(unravel: Fight, ids: object) -> None:
    saved = await opening(unravel, 0)
    await db_mutations.save_combat_state(saved["combat_id"], {**saved, "departed_player_ids": ids}, conn=unravel.pool)
    with pytest.raises(ValueError, match="Invalid departed player IDs"):
        await unravel.reload()


async def test_later_caster_departure_keeps_the_current_approach_save(reset_db_pool) -> None:
    library = ((GUEST, GRASP), (THIRD, GRASP))
    async with defense_fight("druid", ally_archetype="druid", extra_archetypes=("druid",), library=library) as fight:
        host, *reactors = fight.players
        first, later = sorted(reactors)
        mover = fight.enemies[0]
        await set_favor(fight, "kismet", 40)
        state = await fight.reload()
        require_spatial(state)["positions"].update({mover: pos(35), host: pos(5), first: pos(0, 5), later: pos(0, -5)})
        await fight.persist()
        await reload_session(fight)
        await declare_attacks(fight, host, mover)
        with patch("check_resolution.dice_roll", return_value=_d20(4)):
            await open_stage(fight, "movement")
            for caster in (first, later):
                receipt = await tool_receipt(fight, caster, "activate", {"id": GRASP})
                assert not receipt.is_error, receipt.output
            assert (await fight.command("resolve_phase", {}))["fate_offer"]["roll_kind"] == "save"
        await depart_guest(fight, later)
        with patch("check_resolution.dice_roll", return_value=_d20(18)):
            query = await fight.command("query_info", {"kind": "combat"})
        packets = query["settled_fate"]["packets"]
        (grasp,) = [p for p in packets if p.get("ability_id") == GRASP]
        assert (grasp["actor_id"], grasp["condition_inflicted"], grasp["save"]["roll"]) == (first, "restrained", 4)


@pytest.mark.parametrize("owner_leaves", [False, True], ids=["survivor", "owner"])
async def test_departure_settles_inner_fire_for_the_right_owner(reset_db_pool, rolls, owner_leaves) -> None:
    async with defense_fight("mage", fate=True) as fight:
        host, guest = fight.players
        caster = guest if owner_leaves else host
        if owner_leaves:
            await update_player_concentration(host, None)
            await update_player_concentration(guest, "arcane_fly")
            await reload_session(fight)
        await patch_player_record(caster, race="draethar")
        ability = "draethar_inner_fire"
        with rolls({20: [5], 6: [4]}):
            held = await tool_receipt(fight, caster, "activate", {"id": ability})
        assert not held.is_error, held.output
        offer = json.loads(held.output).get("fate_offer")
        assert offer is not None and offer["roller_id"] == caster, held.output
        burned_hp = (await player_row(caster))["hp"]
        await depart_guest(fight, guest)
        record = (await fight.reload()).ability_records[ability]
        assert record["used_by"] == [caster]
        cursor = record.get("continuation")
        query = await fight.command("query_info", {"kind": "combat"})
        if owner_leaves:
            assert cursor is None
            assert fight.sd.fate_offer is None and "settled_fate" not in query
            await fight.command("declare_phase", {"declarations": [defend(host)]})
            assert (await fight.reload()).beat == "resolution"
        else:
            assert cursor is not None and cursor["player_id"] == host
            assert query["settled_fate"]["concentration_broken"] == "arcane_fly"
        assert (await player_row(caster))["hp"] == burned_hp


async def test_departure_clears_the_leavers_held_ally_attack(reset_db_pool) -> None:
    async with defense_fight("warrior", fate=True) as fight:
        run = Run(fight, PRIMARY)
        await run.declare(weapon_attack(run.guest, fight.enemies[0], ""))
        with patch("check_resolution.dice_roll", return_value=_d20(12)):
            offer = await run.pause()
        assert offer["roller_id"] == run.guest
        before = (await fight.reload()).ally_continuation
        assert before is not None and before["attack"]
        await depart_guest(fight, run.guest)
        after = (await fight.reload()).ally_continuation
        assert after is not None and after["attack"] == {}
        await departure.finish(run)
        assert not run.hits(run.guest)


async def test_other_departure_keeps_the_pending_disruption_save(reset_db_pool) -> None:
    async with disruption() as fight:
        run = Run(fight, THIRD)
        offer = await pause_second_doubt(run, run.guest, run.host)
        await depart_guest(fight, run.guest)
        assert fight.sd.fate_offer is not None and fight.sd.fate_offer.id == offer["offer_id"]
        with patch("check_resolution.dice_roll", run.roll):
            await departure.finish(run)
        (doubt,) = [p for p in run.packets if p.get("ability_id") == DOUBT]
        assert (doubt["actor_id"], doubt["save_roll"], doubt["save_success"]) == (run.host, 5, False)


@pytest.mark.parametrize(
    "row",
    [
        Row(id="counteractor", fight=counterattack, leaver=PRIMARY, prepare=riposte, check=original_attack),
        Row(id="doubt-True", fight=disruption, leaver=THIRD, prepare=settled_doubt, check=no_departed_disruption),
        Row(id="wrap-save-in-flight", fight=team(fate=True), prepare=wrap_save, check=survivor_saved),
        Row(id="landed-entomb", fight=architect_with_rogue, prepare=entomb, check=entomb_landed),
    ],
    ids=lambda row: row.id,
)
async def test_departure(reset_db_pool, row: Row) -> None:
    await run_row(row)


async def test_guest_hearthfire_retains_its_source_dc_after_departure(reset_db_pool, rolls) -> None:
    async with defense_fight("mage") as fight:
        host, guest = fight.players
        mover, lookout = fight.enemies
        await patch_player_record(guest, divine_favor={"patron": "kindra", "level": 75, "max": 100})
        await reload_session(fight)
        state = await fight.reload()
        source = state.get_participant(guest)
        survivor = state.get_participant(host)
        assert source is not None and survivor is not None
        source.attributes["wisdom"] = 20
        dc = player_ability_dc(source, "wisdom")
        survivor.hp_current = 10
        require_spatial(state)["positions"].update({host: pos(0), guest: pos(5), mover: pos(30), lookout: pos(40)})
        await fight.persist()
        lit = await tool_receipt(fight, guest, "activate", {"id": HEARTHFIRE})
        assert not lit.is_error, lit.output
        await depart_guest(fight, guest)
        state = await fight.reload()
        departure.assert_departed(state, guest)
        [zone] = state.ability_records[HEARTHFIRE]["zones"]
        assert (zone["source_id"], zone["source_save_dc"]) == (guest, dc)
        image = state.to_dict()
        del image["ability_records"][HEARTHFIRE]["zones"][0]["source_save_dc"]
        await db_mutations.save_combat_state(state.combat_id, image, conn=fight.pool)
        with pytest.raises(ValueError, match=r"departed source.*source_save_dc"):
            await fight.reload()
        await fight.persist()

        await fight.command("declare_phase", {"declarations": [move(mover, 10), defend(host), defend(lookout)]})
        with rolls({20: [dc - 1], 6: [4]}):
            packets = await fight.drain()
        [receipt] = [entry for packet in packets for entry in packet.get("zone_entries", [])]
        assert (receipt["source_id"], receipt["dc"], receipt["success"]) == (guest, dc, False)
        assert "Hearthfire stops" in receipt["dm_cue"]
        assert require_spatial(await fight.reload())["positions"][mover]["x"] == pytest.approx(20)
        [heal] = fight.last_result["ability_effects"][HEARTHFIRE]["heals"]
        assert (heal["source_id"], heal["target_id"], heal["healed"]) == (guest, host, 4)
        assert (await player_row(host))["hp"]["current"] == 14


async def test_rewind_freezes_the_departed_source_in_a_live_hearthfire_checkpoint(unravel: Fight, rolls) -> None:
    _, guest = unravel.ids
    await patch_player(unravel, guest, divine_favor={"patron": "kindra", "level": 75, "max": 100})
    await opening(unravel, 0)
    state = unravel.session.combat_state
    source = state.get_participant(guest)
    source.attributes["wisdom"] = 18
    dc = player_ability_dc(source, "wisdom")
    mover = next(p.id for p in state.participants if not p.is_ally)
    center = require_spatial(state)["positions"][guest]["x"]
    require_spatial(state)["positions"][mover] = pos(center + 25)
    await db_mutations.save_combat_state(state.combat_id, state.to_dict(), conn=unravel.pool)
    await unravel.call("activate", id=HEARTHFIRE, actor=guest)
    await unravel.declare()
    await unravel.finish_round(2)
    saved = (await unravel.reload())["round_checkpoints"][-1]["combat"]
    [previous] = saved["ability_records"][HEARTHFIRE]["zones"]
    assert previous["source_id"] == guest and "source_save_dc" not in previous
    await leave_unravel_guest(unravel, guest)
    await unravel.declare()
    await unravel.finish_round(3)
    await activate(unravel)
    await unravel.reload()
    state = unravel.session.combat_state
    departure.assert_departed(state, guest)
    assert state.ability_records[HEARTHFIRE]["zones"] == [{**previous, "source_save_dc": dc}]
    await declare_solo(unravel, move(mover, center + 10))
    with rolls({20: 1, 6: 2}):
        await unravel.call("resolve_phase")
        result = await unravel.call("resolve_phase")
    offer = result["fate_offer"]
    result = await unravel.call("activate", id="kismet_fates_thread", offer_id=offer["offer_id"], keep="original")
    [receipt] = [entry for packet in result["packets"] for entry in packet.get("zone_entries", [])]
    assert (receipt["source_id"], receipt["dc"], receipt["success"]) == (guest, dc, False)
    assert require_spatial(unravel.session.combat_state)["positions"][mover]["x"] == pytest.approx(center + 15)
