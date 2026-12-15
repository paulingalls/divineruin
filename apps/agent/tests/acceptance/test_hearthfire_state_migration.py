"""Run the production migrations on receipts written by registered combat tools."""

import json
from contextlib import AsyncExitStack
from copy import deepcopy
from typing import Any

import pytest
from _aelora_hearthfire_fixtures import COMPANION, GIFT, hearth, move, point, zone_between_reach_exits
from _mortaen_threshold_fixtures import FOE, active, claw, declare, drain
from _unbound_path_fixtures import world as world
from _zhael_fate_fixtures import defend
from acceptance._guardian_intercept_fixtures import tool_receipt
from acceptance.choir_harness import HOME, ChoirFight
from acceptance.combat_harness_helpers import fresh_session, set_favor
from acceptance.combat_harness_helpers import mock_combat_agent_factory as mock_combat_agent_factory
from acceptance.defensive_reactions_harness import defense_fight, reload_session
from acceptance.mawling_harness import MawlingHarness
from acceptance.test_architect_fight import WORKS
from acceptance.test_architect_fight import enter as enter_architect
from acceptance.test_encounter_participant_marks_migration import run_migration
from acceptance.test_paladin_oath_swear import patch_player
from acceptance.test_still_actions import reveal_and_wake
from acceptance.test_still_anchors import enter as enter_still
from test_aelora_gift import _live_party
from test_patron_engine_aelora_hearthfire_saves import keep_original
from test_patron_engine_valdris import checkpoint, reload_state
from voice_condition_fixtures import participant

import architect_scene
import choir_scene
import db_mutations
import db_queries
import still_scene
from combat_opportunity import STRIKE
from combat_spatial import require_spatial
from combat_state import load_snapshot
from conditions import apply_condition

pytestmark = [pytest.mark.pack_acceptance, pytest.mark.usefixtures("reset_db_pool")]
MIGRATION = "101_ability_combat_records.sql"


def historical(value: Any, found: set[str], *, only: str | None = None) -> Any:
    if isinstance(value, list):
        return [historical(child, found, only=only) for child in value]
    if not isinstance(value, dict):
        return value
    old = {key: historical(child, found, only=only) for key, child in value.items()}
    for field, new, previous in (
        ("zones", "ability_records", "hearthfire_zones"),
        ("heals", "ability_effects", "hearthfire_heals"),
    ):
        if new in old and only in (None, previous):
            owners = old.pop(new)
            assert not owners or set(owners) == {GIFT}
            old[previous] = owners.get(GIFT, {}).get(field, [])
            found.add(previous)
    if "zone_entries" in old and only in (None, "hearthfire_entries"):
        old["hearthfire_entries"] = old.pop("zone_entries")
        found.add("hearthfire_entries")
    if "zone_move" in old and only in (None, "hearthfire_move"):
        route = old.pop("zone_move")
        for contact in route["contacts"]:
            assert contact.pop("ability_key") == GIFT
        old["hearthfire_move"] = route
        found.add("hearthfire_move")
    return old


async def upgrade(world, state, expected_keys: set[str]):
    image = state.to_dict()
    found: set[str] = set()
    old = historical(image, found)
    assert found == expected_keys
    for key in sorted(found):
        refuse = historical(image, set(), only=key)
        await db_mutations.save_combat_state(state.combat_id, refuse, conn=world.pool)
        with pytest.raises(ValueError, match=rf"{key}.*101"):
            await reload_state(world)
    await db_mutations.save_combat_state(state.combat_id, old, conn=world.pool)
    await run_migration(world.pool, MIGRATION)
    assert (await reload_state(world)).to_dict() == image


async def test_live_zone_and_captured_checkpoint_keep_their_clocks_and_admission(world, rolls):
    async with hearth(world) as call:
        state = active(world)
        require_spatial(state)["positions"][FOE] = point(30)
        other = "mawling_2"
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
        state = active(world)
        [zone] = state.ability_records[GIFT]["zones"]
        assert zone["rounds_remaining"] == 2 and zone["admitted_ids"] == [FOE]
        assert zone["failed_rounds"] == {other: 1}
        assert state.round_checkpoints[-1]["combat"]["ability_records"][GIFT]["zones"] == [zone]
        history_only = state.to_dict()
        history_only["round_checkpoints"] = historical(history_only["round_checkpoints"], set())
        await db_mutations.save_combat_state(state.combat_id, history_only, conn=world.pool)
        with pytest.raises(ValueError, match=r"hearthfire_zones.*101"):
            await reload_state(world)
        await upgrade(world, state, {"hearthfire_zones"})
        updated = "SELECT xmin::text FROM combat_instances WHERE combat_id = $1"
        version = await world.pool.fetchval(updated, state.combat_id)
        await run_migration(world.pool, MIGRATION)
        assert await world.pool.fetchval(updated, state.combat_id) == version
        await declare(world, call, move(FOE, 30))
        with rolls({6: [4]}):
            _, result = await drain(world, call)
        assert isinstance(result, dict)
        assert result["ability_effects"][GIFT]["heals"][0]["rolled"] == 4
        assert result["ability_effects"][GIFT]["zones"][0]["rounds_remaining"] == 1


@pytest.mark.parametrize("melee", [False, True], ids=["direct", "held-melee"])
async def test_held_contact_resumes_from_migrated_sql_row(world, rolls, melee):
    async with hearth(world) as call:
        state = active(world)
        require_spatial(state)["positions"][FOE] = point(30)
        await checkpoint(world)
        await call("activate", id=GIFT)
        await declare(world, call, claw(world) if melee else move(FOE, 10))
        with rolls({20: [3]}):
            await call("resolve_phase")
            offer = (await call("resolve_phase"))["fate_offer"]
        await upgrade(world, active(world), {"hearthfire_zones", "hearthfire_move"})
        with rolls({6: 4}):
            result = await keep_original(world, call, offer)
        [receipt] = [entry for packet in result["packets"] for entry in packet.get("zone_entries", [])]
        assert (receipt["roll"], receipt["success"]) == (3, False)
        assert require_spatial(active(world))["positions"][FOE]["x"] == pytest.approx(20)


async def test_paused_wrap_resumes_with_the_original_heals(world, rolls):
    async with hearth(world) as call:
        await call("activate", id=GIFT)
        state = active(world)
        owner = world.ids[0]
        participant(state, owner).conditions = apply_condition([], "frightened", source=FOE, duration=3)
        state.ability_records[GIFT]["zones"][0]["rounds_remaining"] = 1
        await checkpoint(world)
        await declare(world, call)
        with rolls({6: [4], 20: [3, 18]}):
            await call("resolve_phase")
            paused = await call("resolve_phase")
        receipts = paused["ability_effects"][GIFT]["heals"]
        assert receipts and paused["fate_offer"]["die"] == 18
        assert participant(active(world), owner).hp_current == 100
        await upgrade(world, active(world), {"hearthfire_zones", "hearthfire_heals"})
        with rolls({}):
            settled = await keep_original(world, call, paused["fate_offer"])
        assert settled["ability_effects"][GIFT] == {"heals": receipts, "zones": []}
        assert active(world).ability_records == {} and active(world).wrap_continuation is None


@pytest.mark.parametrize("scene", ["architect", "still"])
async def test_dormant_combat_snapshot_migrates_before_scene_reentry(scene):
    architect = scene == "architect"
    module = architect_scene if architect else still_scene
    fight = MawlingHarness()
    location = WORKS if architect else "ashmark_still"
    try:
        await fight.prepare((20,), companion=None, location=location)
        if architect:
            await enter_architect(fight)
        else:
            await reveal_and_wake(fight)
        key = module.key(location)
        player = fight.players[0]
        await set_favor(fight, "aelora", 75)
        await fight.command("activate", {"id": GIFT})
        state = await fight.reload()
        await fight.command("end_combat", {"outcome": "fled"})
        expected = module.read(await db_queries.get_player(player), location)
        assert expected is not None and expected["status"] == "dormant"
        found: set[str] = set()
        old = historical(expected, found)
        assert old["snapshot"]["hearthfire_zones"] and found == {"hearthfire_zones"}
        await db_mutations.set_player_flag(player, key, json.dumps(old))
        await db_mutations.set_player_flag(player, "unrelated_flag", "unchanged")
        await fresh_session(fight)
        enter = enter_architect if architect else enter_still
        saved = module.read(await db_queries.get_player(player), location)
        assert saved is not None
        with pytest.raises(ValueError, match=r"hearthfire_zones.*101"):
            module.restore(deepcopy(state), saved)
        await run_migration(fight.pool, MIGRATION)
        row = await db_queries.get_player(player)
        restored = module.read(row, location)
        assert row is not None and restored is not None
        assert restored == expected and row["flags"]["unrelated_flag"] == "unchanged"
        assert load_snapshot(restored["snapshot"]).ability_records == expected["snapshot"]["ability_records"]
        await enter(fight)
    finally:
        await fight.close()


async def test_choir_pointer_and_dormant_participant_receipt_are_unchanged():
    fight = ChoirFight()
    try:
        await fight.setup(("cleric",))
        await fight.enter()
        await set_favor(fight, "aelora", 75)
        await fight.command("activate", {"id": GIFT})
        player = fight.players[0]
        pointer = choir_scene.read(await db_queries.get_player(player), HOME)
        state = await fight.reload()
        expected = state.to_dict()
        found: set[str] = set()
        await db_mutations.save_combat_state(state.combat_id, historical(expected, found), conn=fight.pool)
        assert found == {"hearthfire_zones"}
        await run_migration(fight.pool, MIGRATION)
        assert (await fight.reload()).to_dict() == expected
        assert choir_scene.read(await db_queries.get_player(player), HOME) == pointer

        await fight.command("end_combat", {"outcome": "fled"})
        row = await db_queries.get_player(player)
        dormant = choir_scene.read(row, HOME)
        assert dormant is not None and dormant["status"] == "dormant"
        assert "ability_records" not in dormant["owner"]
        await run_migration(fight.pool, MIGRATION)
        updated = await db_queries.get_player(player)
        assert updated is not None and row is not None
        assert updated["flags"][choir_scene.key(HOME)] == row["flags"][choir_scene.key(HOME)]
        assert choir_scene.read(updated, HOME) == dormant
    finally:
        await fight.close()


async def test_migrated_two_zone_traversal_keeps_the_completed_contact(rolls):
    async with defense_fight("mage", extra_archetypes=("mage",)) as fight, AsyncExitStack() as cleanup:
        first, second, fate = fight.players
        mover, lookout = fight.enemies
        await set_favor(fight, "aelora", 75)
        await patch_player(second, divine_favor={"patron": "aelora", "level": 75, "max": 100})
        await patch_player(fate, divine_favor={"patron": "zhael", "level": 40, "max": 100})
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
                {"id": "zhael_fates_thread", "offer_id": first_pause["fate_offer"]["offer_id"], "keep": "original"},
            )
        assert not held.is_error, held.output
        offer = json.loads(held.output)["fate_offer"]
        state = await fight.reload()
        expected = state.to_dict()
        found: set[str] = set()
        old = historical(expected, found)
        assert found == {"hearthfire_zones", "hearthfire_move"}
        route = old["held_actions"][0]["roll_steps"]["traversal"]["hearthfire_move"]
        [completed] = route["entries"]
        assert completed["source_id"] == first and completed["roll"] == 18
        legacy_progress = {**expected, "held_actions": old["held_actions"]}
        await db_mutations.save_combat_state(state.combat_id, legacy_progress, conn=fight.pool)
        with pytest.raises(ValueError, match=r"hearthfire_move.*101"):
            await fight.reload()
        await db_mutations.save_combat_state(state.combat_id, old, conn=fight.pool)
        await run_migration(fight.pool, MIGRATION)
        assert (await fight.reload()).to_dict() == expected
        with rolls({6: 4}):
            resumed = await tool_receipt(
                fight, fate, "activate", {"id": "zhael_fates_thread", "offer_id": offer["offer_id"], "keep": "original"}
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


async def test_migrated_opportunity_route_keeps_an_already_reported_entry(world, rolls):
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
        await upgrade(world, active(world), {"hearthfire_zones", "hearthfire_entries"})
        with rolls({20: [1], 6: 4}):
            packets, _ = await drain(world, call)
        [attack] = [packet for packet in packets if packet.get("actor_id") == FOE and "zone_entries" in packet]
        assert attack["zone_entries"] == [entry] and attack["attack_resolved"]
