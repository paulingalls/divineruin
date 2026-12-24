"""Check Hearthfire state across combat reloads and scene reentry."""

import json
from contextlib import AsyncExitStack

import pytest
from _kindra_hearthfire_fixtures import COMPANION, GIFT, hearth, move, point, zone_between_reach_exits
from _kismet_fate_fixtures import defend
from _mortaen_threshold_fixtures import FOE, active, claw, declare, drain
from _unbound_path_fixtures import world as world
from acceptance._guardian_intercept_fixtures import tool_receipt
from acceptance.choir_harness import HOME, ChoirFight
from acceptance.combat_harness_helpers import fresh_session, set_favor
from acceptance.combat_harness_helpers import mock_combat_agent_factory as mock_combat_agent_factory
from acceptance.defensive_reactions_harness import defense_fight, reload_session
from acceptance.gnasher_harness import GnasherHarness
from acceptance.test_architect_fight import WORKS
from acceptance.test_architect_fight import enter as enter_architect
from acceptance.test_paladin_oath_swear import patch_player
from acceptance.test_still_actions import reveal_and_wake
from acceptance.test_still_anchors import enter as enter_still
from test_kindra_gift import _live_party
from test_patron_engine_kindra_hearthfire_saves import keep_original
from test_patron_engine_valdris import checkpoint, reload_state
from voice_condition_fixtures import participant

import architect_scene
import choir_scene
import db_queries
import still_scene
from combat_opportunity import STRIKE
from combat_spatial import require_spatial
from combat_state import load_snapshot

pytestmark = [pytest.mark.pack_acceptance, pytest.mark.usefixtures("reset_db_pool")]


async def test_live_zone_and_captured_checkpoint_keep_their_clocks_and_admission(world, rolls):
    async with hearth(world) as call:
        state = active(world)
        require_spatial(state)["positions"][FOE] = point(30)
        other = "gnasher_2"
        participant(state, FOE).initiative = 30
        participant(state, other).initiative = 25
        await checkpoint(world)
        await call("activate", id=GIFT)
        await declare(world, call, move(FOE, 10), move(other, 18))
        with rolls({20: [19, 2], 6: [4]}):
            await call("resolve_phase")
            held = await call("resolve_phase")
            second = await keep_original(world, call, held["fate_offer"])
            settled = await keep_original(world, call, second["fate_offer"])
            assert settled["round"] == 2
        state = await reload_state(world)
        [zone] = state.ability_records[GIFT]["zones"]
        assert zone["rounds_remaining"] == 2 and zone["admitted_ids"] == [FOE]
        assert zone["failed_rounds"] == {other: 1}
        assert state.round_checkpoints[-1]["combat"]["ability_records"][GIFT]["zones"] == [zone]
        await declare(world, call, move(FOE, 30))
        with rolls({6: [4]}):
            _, result = await drain(world, call)
        assert isinstance(result, dict)
        assert result["ability_effects"][GIFT]["heals"][0]["rolled"] == 4
        assert result["ability_effects"][GIFT]["zones"][0]["rounds_remaining"] == 1


@pytest.mark.parametrize("melee", [False, True], ids=["direct", "held-melee"])
async def test_held_contact_resumes_from_saved_combat(world, rolls, melee):
    async with hearth(world) as call:
        state = active(world)
        require_spatial(state)["positions"][FOE] = point(30)
        await checkpoint(world)
        await call("activate", id=GIFT)
        await declare(world, call, claw(world) if melee else move(FOE, 10))
        with rolls({20: [3]}):
            await call("resolve_phase")
            offer = (await call("resolve_phase"))["fate_offer"]
        await reload_state(world)
        with rolls({6: 4}):
            result = await keep_original(world, call, offer)
        [receipt] = [entry for packet in result["packets"] for entry in packet.get("zone_entries", [])]
        assert (receipt["roll"], receipt["success"]) == (3, False)
        assert require_spatial(active(world))["positions"][FOE]["x"] == pytest.approx(20)


@pytest.mark.parametrize("scene", ["architect", "still"])
async def test_dormant_hearthfire_snapshot_allows_scene_reentry(scene):
    architect = scene == "architect"
    module = architect_scene if architect else still_scene
    fight = GnasherHarness()
    location = WORKS if architect else "ashmark_still"
    try:
        await fight.prepare((20,), companion=None, location=location)
        if architect:
            await enter_architect(fight)
        else:
            await reveal_and_wake(fight)
        player = fight.players[0]
        await set_favor(fight, "kindra", 75)
        await fight.command("activate", {"id": GIFT})
        [zone] = (await fight.reload()).ability_records[GIFT]["zones"]
        await fight.command("end_combat", {"outcome": "fled"})
        expected = module.read(await db_queries.get_player(player), location)
        assert expected is not None and expected["status"] == "dormant"
        assert load_snapshot(expected["snapshot"]).ability_records[GIFT]["zones"] == [zone]
        await fresh_session(fight)
        enter = enter_architect if architect else enter_still
        await enter(fight)
    finally:
        await fight.close()


async def test_choir_pointer_and_dormant_owner_stay_outside_ability_records():
    fight = ChoirFight()
    try:
        await fight.setup(("cleric",))
        await fight.enter()
        await set_favor(fight, "kindra", 75)
        await fight.command("activate", {"id": GIFT})
        player = fight.players[0]
        pointer = choir_scene.read(await db_queries.get_player(player), HOME)
        assert pointer is not None and pointer["status"] == "combat"
        assert GIFT in (await fight.reload()).ability_records
        await fight.command("end_combat", {"outcome": "fled"})
        row = await db_queries.get_player(player)
        dormant = choir_scene.read(row, HOME)
        assert dormant is not None and dormant["status"] == "dormant"
        assert "ability_records" not in dormant["owner"]
    finally:
        await fight.close()


async def test_reloaded_two_zone_traversal_keeps_the_completed_contact(rolls):
    async with defense_fight("mage", extra_archetypes=("mage",)) as fight, AsyncExitStack() as cleanup:
        first, second, fate = fight.players
        mover, lookout = fight.enemies
        await set_favor(fight, "kindra", 75)
        await patch_player(second, divine_favor={"patron": "kindra", "level": 75, "max": 100})
        await patch_player(fate, divine_favor={"patron": "kismet", "level": 40, "max": 100})
        await reload_session(fight)
        lifecycle = _live_party(fight.sd, *fight.players)
        cleanup.push_async_callback(lifecycle.aclose)
        state = await fight.reload()
        participant(state, first).attributes["wisdom"] = 6
        participant(state, second).attributes["wisdom"] = 20
        spatial = require_spatial(state)
        spatial["positions"].update(
            {first: point(0), second: point(-20), fate: point(-30), mover: point(25), lookout: point(40)}
        )
        spatial["speeds"][mover] = 60
        await fight.persist()
        for owner in (first, second):
            lit = await tool_receipt(fight, owner, "activate", {"id": GIFT})
            assert not lit.is_error, lit.output
        await fight.command(
            "declare_phase",
            {"declarations": [move(mover, -10), *(defend(actor) for actor in (*fight.players, lookout))]},
        )
        with rolls({20: [18]}):
            await fight.command("resolve_phase", {})
            first_pause = await fight.command("resolve_phase", {})
        with rolls({20: [2]}):
            held = await tool_receipt(
                fight,
                fate,
                "activate",
                {"id": "kismet_fates_thread", "offer_id": first_pause["fate_offer"]["offer_id"], "keep": "original"},
            )
        assert not held.is_error, held.output
        offer = json.loads(held.output)["fate_offer"]
        state = await fight.reload()
        route = state.to_dict()["held_actions"][0]["roll_steps"]["traversal"]["zone_move"]
        [completed] = route["entries"]
        assert completed["source_id"] == first and completed["roll"] == 18
        with rolls({6: 4}):
            resumed = await tool_receipt(
                fight,
                fate,
                "activate",
                {"id": "kismet_fates_thread", "offer_id": offer["offer_id"], "keep": "original"},
            )
        assert not resumed.is_error, resumed.output
        [entries] = [
            packet["zone_entries"] for packet in json.loads(resumed.output)["packets"] if "zone_entries" in packet
        ]
        assert entries[0] == completed
        assert [(entry["source_id"], entry["roll"], entry["dc"], entry["success"]) for entry in entries] == [
            (first, 18, 9, True),
            (second, 2, 14, False),
        ]
        saved = await fight.reload()
        first_zone, second_zone = saved.ability_records[GIFT]["zones"]
        assert first_zone["admitted_ids"] == [mover] and second_zone["failed_rounds"] == {mover: 1}
        assert require_spatial(saved)["positions"][mover]["x"] == pytest.approx(-5)


async def test_reloaded_opportunity_route_keeps_an_already_reported_entry(world, rolls):
    async with hearth(world) as call:
        owner, guest = world.ids
        await zone_between_reach_exits(world, call, enemy_hp=50)
        await declare(world, call, {**claw(world, reach=5), "target_id": COMPANION})
        await call("resolve_phase")
        paused = await call("resolve_phase")
        assert [reaction["actor_id"] for reaction in paused["next"]["waiting_on"]["reactions"]] == [owner]
        await reload_state(world)
        with rolls({20: [18, 16], 4: 4, 6: 4, 8: 4}):
            with world.ctx.userdata._bind_authenticated_actor(owner, 1, lambda *_: None):
                await call("activate", id=STRIKE)
            resumed = await call("resolve_phase")
        [pending] = [packet for packet in resumed["packets"] if packet.get("attack_pending")]
        [entry] = pending["zone_entries"]
        assert entry["roll"] == 16 and pending["moved_ft"] == 20
        assert [reaction["actor_id"] for reaction in resumed["next"]["waiting_on"]["reactions"]] == [guest]
        await reload_state(world)
        with rolls({20: [1], 6: 4}):
            packets, _ = await drain(world, call)
        [attack] = [packet for packet in packets if packet.get("actor_id") == FOE and "zone_entries" in packet]
        assert attack["zone_entries"] == [entry] and attack["attack_resolved"]
