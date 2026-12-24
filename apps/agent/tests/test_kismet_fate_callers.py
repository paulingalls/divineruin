from dataclasses import replace

import pytest
from _kismet_fate_fixtures import attack, defend, fate_combat_tools, fate_party, game_tools, open_offer, seat_follower
from _unbound_path_fixtures import row
from _unbound_path_fixtures import world as world
from acceptance._capstone_helpers import _build_state, _enemy, _player
from acceptance._encounter_registry_helpers import replace_family
from acceptance.test_kaelen_iron_resolve_capstone import required_player
from livekit.agents.llm import ToolError
from sample_fixtures import published_payloads
from voice_condition_fixtures import place_actors

import db_mutations
import encounter_registry
from activate_tools import activate
from check_tools import check
from combat_end import end_combat
from combat_turn import declare_phase, resolve_phase
from session_data import CombatState, SessionData

# Requires the shipped kismet_fates_thread row.
pytestmark = pytest.mark.pack_acceptance


async def attack_choice(world):
    await seat_follower(world)
    player_id = world.ids[0]
    state = _build_state(player_id, player_id, [_enemy("foe", 30)])
    assert state.spatial is not None
    state.spatial["positions"]["foe"] = {"x": 20, "y": 0, "z": 0}
    state.spatial["speeds"][player_id] = 30
    session = world.ctx.userdata
    call = fate_combat_tools(session, state)
    try:
        await call("declare_phase", declarations=[attack(player_id, "foe"), defend("foe")])
        with world.rolls({20: [1, 20]}):
            offered, offer = await open_offer(call, "resolve_phase", kind="attack", roller=player_id)
            assert offered["next"] == {"phase": "resolution", "verbs": ["activate"], "waiting_on": None}
            held = session.combat_state
            assert held is not None and held.spatial is not None
            moved = dict(held.spatial["positions"][player_id])
            assert moved["x"] == 15
            assert offer["die"] == 1 and required_player(session.combat_state, "foe").hp_current == 30
            shown = await call("activate", id="kismet_fates_thread", offer_id=offer["offer_id"])
            assert shown["reroll"]["die"] == 20
            assert required_player(session.combat_state, "foe").hp_current == 30
        with world.rolls({8: [4, 4]}):
            settled = await call("activate", id="kismet_fates_thread", offer_id=offer["offer_id"], keep="reroll")
        packet = settled["packets"][0]
        assert packet["hit"] and packet["critical"] and packet["damage"] == 8
        saved = await db_mutations.load_combat_state(state.combat_id)
        assert saved is not None and saved.spatial is not None
        assert required_player(saved, "foe").hp_current == 22
        assert packet["closed_distance"] and packet["moved_ft"] == 15
        assert saved.spatial["positions"][player_id] == moved == packet["destination"]
        assert (await row(world, 0))["patron_gifts"]["kismet_fates_thread"] == {"uses_spent": 1}
    finally:
        await db_mutations.delete_combat_state(state.combat_id)


SCENARIOS = {"kismet_fates_thread": ("kismet_fate:activate", attack_choice, [()])}


async def test_nested_ally_offers_delay_incoming_tool_until_both_settle(world):
    host, guest = world.ids
    await seat_follower(world)
    state = _build_state(host, host, [_enemy("foe", 30)], first_attack_resolved=True)
    state.participants.append(_player(guest))
    state.initiative_order.insert(1, guest)
    required_player(state, host).initiative = 20
    place_actors(state)
    session = world.ctx.userdata
    session.combat_state = state
    try:
        async with fate_party(world):
            call = game_tools(session, declare_phase, resolve_phase, check)
            narrative = {"kind": "dice", "notation": "1d4"}
            await call("declare_phase", declarations=[attack(host, "foe"), attack(guest, "foe"), defend("foe")])
            with world.rolls({20: [19, 19], 8: [4, 4, 4], 4: [1]}):
                original = (await call("resolve_phase"))["fate_offer"]
                partial = await call("check", roll=narrative)
                assert partial["fate_offer"]["offer_id"] != original["offer_id"]
                assert partial["fate_offer"]["roller_id"] == guest and partial["packets"][0]["actor_id"] == host
                assert partial["packets"][0]["damage"] == 8
                assert required_player(session.combat_state, "foe").hp_current == 22
                assert [e.get("roll_type") for e in published_payloads(session.room) if e["type"] == "dice_roll"] == [
                    "attack"
                ]
                result = await call("check", roll=narrative)
            assert result["notation"] == "1d4" and result["settled_fate"]["packets"][0]["actor_id"] == guest
            assert required_player(session.combat_state, "foe").hp_current == 18
            assert [e.get("roll_type") for e in published_payloads(session.room) if e["type"] == "dice_roll"] == [
                "attack",
                "attack",
                "narrative",
            ]
    finally:
        await db_mutations.delete_combat_state(state.combat_id)


async def test_reload_applies_original_and_preserves_spend(world):
    host = world.ids[0]
    await seat_follower(world)
    state = _build_state(host, host, [_enemy("foe", 30)])
    world.ctx.userdata.combat_state = state
    call = game_tools(world.ctx.userdata, declare_phase, resolve_phase, activate)
    try:
        await call("declare_phase", declarations=[attack(host, "foe"), defend("foe")])
        with world.rolls({20: [19, 1]}):
            offer = (await call("resolve_phase"))["fate_offer"]
            await call("activate", id="kismet_fates_thread", offer_id=offer["offer_id"])
            fresh = SessionData(player_id=host, location_id="accord_guild_hall")
            fresh.combat_state = await db_mutations.load_combat_state(state.combat_id)
            with pytest.raises(ToolError, match="resolve_phase"):
                await game_tools(fresh, end_combat)("end_combat", outcome="fled")
            assert await db_mutations.load_combat_state(state.combat_id) is not None
            with world.rolls({8: [4, 4]}):
                done = await game_tools(fresh, resolve_phase)("resolve_phase")

        assert done["beat"] == "narration" and "fate_offer" not in done
        assert done["packets"][0]["critical"] and required_player(fresh.combat_state, "foe").hp_current == 22
        assert (await row(world, 0))["patron_gifts"]["kismet_fates_thread"] == {"uses_spent": 1}
        assert fresh.combat_state is not None
        assert fresh.combat_state.ally_continuation is None and len(fresh.combat_state.held_actions) == 1
    finally:
        await db_mutations.delete_combat_state(state.combat_id)


async def test_second_swing_after_a_rerolled_held_swing_uses_its_own_die(world):
    await seat_follower(world)
    pid = world.ids[0]
    target = _enemy("foe", 60)
    state = _build_state(pid, pid, [target])
    attacker = required_player(state, pid)
    attacker.attack_mod = 25
    attacker.enhancers = ["extra_attack"]
    session = world.ctx.userdata
    call = fate_combat_tools(session, state)
    try:
        await call("declare_phase", declarations=[attack(pid, "foe"), defend("foe")])
        with world.rolls({20: [20, 15, 14], 8: [4, 4]}):
            offer = (await call("resolve_phase"))["fate_offer"]
            fate = {"id": "kismet_fates_thread", "offer_id": offer["offer_id"]}
            await call("activate", **fate)
            result = await call("activate", **fate, keep="reroll")
        assert "fate_offer" not in result
        rolls = [e["roll"] for e in published_payloads(session.room) if e["type"] == "dice_roll"]
        assert rolls == [15, 14]
    finally:
        await db_mutations.delete_combat_state(state.combat_id)


@pytest.mark.parametrize(("original", "kept", "damage"), [(1, 19, 4), (19, 1, 0)])
async def test_hostile_attack_holds_before_impact(world, original, kept, damage):
    await seat_follower(world)
    player_id = world.ids[0]
    state = _build_state(player_id, player_id, [_enemy("foe", 30)])
    session = world.ctx.userdata
    call = fate_combat_tools(session, state)
    strike = {**attack("foe", player_id), "action": "Scimitar"}
    try:
        await call("declare_phase", declarations=[defend(player_id), strike])
        await call("resolve_phase")
        with world.rolls({20: [original, kept]}):
            _, offer = await open_offer(call, "resolve_phase", kind="attack", roller="foe")
            assert offer["die"] == original
            assert offer["abilities"] == [{"id": "kismet_fates_thread", "eligible_followers": [player_id]}]
            held = await db_mutations.load_combat_state(state.combat_id)
            assert held is not None
            assert "choir_aura" not in held.held_actions[0].get("roll_steps", {})
            assert required_player(held, player_id).hp_current == 100
            args = {"id": "kismet_fates_thread", "offer_id": offer["offer_id"]}
            await call("activate", **args)
        with world.rolls({6: [4]} if damage else {}):
            settled = await call("activate", **args, keep="reroll")
        assert settled["packets"][0]["roll"] == kept
        assert settled["packets"][0]["damage"] == damage
        persisted = await db_mutations.load_combat_state(state.combat_id)
        assert required_player(persisted, player_id).hp_current == 100 - damage
        with pytest.raises(ToolError, match="current"):
            await call("activate", **args, keep="reroll")
    finally:
        await db_mutations.delete_combat_state(state.combat_id)


async def test_wrap_holds_clearing_saves_and_recovers_next_original(world):
    from combat_turn import consume_legendary_action
    from conditions import apply_condition, has_condition
    from encounter_roles import EncounterRole

    await seat_follower(world)
    pid = world.ids[0]
    foe = _enemy("foe", 30)
    foe.role = EncounterRole.BOSS
    state = _build_state(pid, pid, [foe])
    state.veil_ward = {"source": "paladin", "rounds_remaining": 3}
    player = required_player(state, pid)
    player.conditions = apply_condition([], "frightened", source=foe.id, duration=3)
    player.conditions = apply_condition(player.conditions, "blessed", source="divine_bless", sustaining_caster_id=pid)
    player.saving_throw_proficiencies = ["wisdom"]
    foe.conditions = apply_condition([], "frightened", source=pid, duration=3)
    session = world.ctx.userdata
    call = fate_combat_tools(session, state)
    try:
        await call("declare_phase", declarations=[defend(pid), defend(foe.id)])
        await call("resolve_phase")
        with world.rolls({20: [7, 18], 4: [1]}):
            held = (await call("resolve_phase"))["fate_offer"]
            assert held["roll_kind"] == "save" and held["roller_id"] == pid
            assert has_condition(required_player(session.combat_state, pid).conditions, "frightened")
            next_result = await call("activate", id="kismet_fates_thread", offer_id=held["offer_id"], keep="original")
            next_offer = next_result["fate_offer"]
            assert next_offer["roller_id"] == foe.id and next_offer["offer_id"] != held["offer_id"]
            fresh = SessionData(player_id=pid, location_id="accord_guild_hall")
            fresh.combat_state = await db_mutations.load_combat_state(state.combat_id)
            player = required_player(fresh.combat_state, pid)
            assert has_condition(player.conditions, "frightened") and has_condition(player.conditions, "blessed")
            assert has_condition(required_player(fresh.combat_state, foe.id).conditions, "frightened")
            fresh.resonance.current = 9
            resumed = game_tools(fresh, resolve_phase, consume_legendary_action)
            with pytest.raises(ToolError, match="resolve_phase"):
                await resumed("consume_legendary_action", boss_id=foe.id, action_id="", target_id="", reshape=[])
            result = await resumed("resolve_phase")

        assert result["round"] == 2 and result["beat"] == "declaration"
        assert fresh.resonance.current == 8
        assert result["legendary_available"][0]["actor_id"] == foe.id
        persisted = await db_mutations.load_combat_state(state.combat_id)
        assert persisted is not None and persisted.veil_ward == {"source": "paladin", "rounds_remaining": 2}
        assert not has_condition(required_player(persisted, foe.id).conditions, "frightened")
    finally:
        await db_mutations.delete_combat_state(state.combat_id)


async def test_area_holds_each_catalog_target_in_order_across_reload(world):
    from _kismet_fate_choir import area_across_reload

    await area_across_reload(world)


async def test_combined_attack_pauses_concentration_before_condition_save(world):
    from conditions import apply_condition, has_condition
    from db_mutations_concentration import update_player_concentration

    await seat_follower(world)
    pid = world.ids[0]
    foe = _enemy("foe", 30)
    foe.action_pool = [
        {
            **foe.action_pool[0],
            "applies_condition": "deafened",
            "save": "constitution",
            "dc": 15,
        }
    ]
    state = _build_state(pid, pid, [foe])
    required_player(state, pid).conditions = apply_condition(
        [], "blessed", source="divine_bless", sustaining_caster_id=pid
    )
    session = world.ctx.userdata
    session.combat_state = state
    session.concentration.spell_id = "divine_bless"
    await update_player_concentration(pid, "divine_bless")
    call = game_tools(session, declare_phase, resolve_phase, activate)

    async def keep(offer):
        return await call("activate", id="kismet_fates_thread", offer_id=offer["offer_id"], keep="original")

    try:
        await call("declare_phase", declarations=[defend(pid), {**attack(foe.id, pid), "action": "Scimitar"}])
        await call("resolve_phase")
        with world.rolls({20: [19, 7, 11], 6: [4], 4: [1]}):
            strike = (await call("resolve_phase"))["fate_offer"]
            held_concentration = (await keep(strike))["fate_offer"]
            assert held_concentration["roller_id"] == pid and held_concentration["die"] == 7
            assert session.concentration.spell_id == "divine_bless"
            assert required_player(session.combat_state, pid).hp_current == 96
            assert has_condition(required_player(session.combat_state, pid).conditions, "blessed")
            held_condition = (await keep(held_concentration))["fate_offer"]
            assert held_condition["die"] == 11 and held_condition["offer_id"] != held_concentration["offer_id"]
            assert session.concentration.spell_id is None
            assert not has_condition(required_player(session.combat_state, pid).conditions, "deafened")
            result = await keep(held_condition)

        player = required_player(await db_mutations.load_combat_state(state.combat_id), pid)
        assert player.hp_current == 96
        assert has_condition(player.conditions, "deafened") and not has_condition(player.conditions, "blessed")
        assert result["packets"][0]["concentration_broken"] == "divine_bless"
    finally:
        await db_mutations.delete_combat_state(state.combat_id)


async def test_choir_aura_and_search_offer_in_order(world):
    from _kismet_fate_choir import aura_and_search

    await aura_and_search(world)


async def test_choir_shield_saves_before_arcane_bolt_attacks(world):
    from _kismet_fate_choir import shield_and_bolt

    await shield_and_bolt(world)


async def test_hostile_ability_holds_foes_save_after_one_charge(world):
    from _kismet_fate_choir import hostile_condition_ability

    await hostile_condition_ability(world)


@pytest.mark.parametrize("countercharm", [False, True])
@pytest.mark.parametrize("save_succeeds", [True, False])
async def test_choir_melody_waits_before_duration(world, save_succeeds, countercharm):
    from _kismet_fate_choir import melody

    await melody(world, save_succeeds, countercharm)


async def test_registered_condition_controls_held_save_advantage(world, monkeypatch) -> None:
    from _kismet_fate_choir import melody

    choir = next(family for family in encounter_registry.action_families() if family.key == "choir")
    replace_family(monkeypatch, choir.key, actions=replace(choir.actions, kind_conditions=(("charm", "blinded"),)))
    await melody(world, False, True, expects_advantage=False)


@pytest.mark.parametrize("reload", [False, True])
async def test_inner_fire_applies_one_burn_before_concentration_choice(world, reload):
    from _kismet_fate_damage import inner_fire

    await inner_fire(world, reload)


async def test_gnasher_turn_start_resumes_after_concentration_without_reburn(world):
    from _kismet_fate_damage import gnasher_turn_start

    await gnasher_turn_start(world)


async def test_default_hostile_fate_leaves_the_new_reaction_unspent(world):
    from _kismet_fate_damage import post_roll_window

    await post_roll_window(world)


@pytest.mark.parametrize(("original", "kept"), [(8, 19), (19, 8)])
async def test_hostile_multiattack_and_corrosion_hold_each_roll(world, original, kept):
    from _kismet_fate_damage import hostile_multiattack_and_held_item

    await hostile_multiattack_and_held_item(world, original, kept)


@pytest.mark.parametrize(
    "producer", ["initiative", "shove", "reaction_contest", "experimentation", "echo_and_narrative"]
)
async def test_excluded_rolls_reach_their_effect_without_a_fate_offer(world, producer):
    import _kismet_fate_exclusions

    await getattr(_kismet_fate_exclusions, producer)(world)


@pytest.mark.parametrize("target_hp", [3, 9])
async def test_ally_swings_reoffer_until_the_target_falls(world, target_hp):
    from _kismet_fate_damage import ally_swings

    await ally_swings(world, target_hp)


async def test_terminal_hostile_settlement_skips_clearing_rolls_and_dispatch(world):
    from _kismet_fate_damage import terminal_hostile_save

    await terminal_hostile_save(world)


async def test_choir_hostile_aura_recovers_an_outstanding_original(world):
    from _kismet_fate_choir import hostile_aura_reload

    await hostile_aura_reload(world)


@pytest.mark.parametrize(
    ("hostile", "blocked", "outside_reach"),
    [(False, False, False), (True, False, False), (True, True, False), (True, False, True)],
)
async def test_melody_approach_waits_for_aura_fate(world, hostile: bool, blocked: bool, outside_reach: bool) -> None:
    from _kismet_fate_choir import choir_state
    from _kismet_fate_fixtures import keep_original
    from acceptance.choir_harness import ability
    from acceptance.gnasher_harness import drain_round
    from voice_condition_fixtures import participant, spatial_record

    from condition_catalog import IRON_STANCE
    from conditions import apply_condition

    pid = world.ids[0]
    session, state, choir = await choir_state(world)
    target = pid
    if hostile:
        guard = _enemy("guard", 30)
        state.participants.append(guard)
        state.initiative_order.append(guard.id)
        place_actors(state)
        target = guard.id
    spatial = spatial_record(state)
    origin = {**spatial["positions"][choir.id], "x": spatial["positions"][choir.id]["x"] + 20}
    spatial["positions"][target] = origin
    spatial["speeds"][target] = 10
    declarations = [defend(pid)]
    if hostile and not blocked:
        spatial["positions"][pid] = {**origin, "x": origin["x"] - (3 if outside_reach else 5)}
        declarations.append(attack(target, pid, participant(state, target).action_pool[0]["name"]))
    elif hostile:
        declarations.append(defend(target))
    call = game_tools(session, declare_phase, resolve_phase, activate)

    async def reload() -> CombatState:
        saved = await db_mutations.load_combat_state(state.combat_id)
        assert saved is not None
        return saved

    try:
        await call("declare_phase", declarations=[defend(pid), ability(choir.id, "Stolen Melody", target)])
        with world.rolls({20: [20, 1], 4: [4], 6: 1}):
            packets, _ = await drain_round(session, lambda verb, arguments: call(verb, **arguments), reload)
        assert any(packet.get("condition_inflicted") == "charmed" for packet in packets)
        await seat_follower(world)
        if blocked:
            current = session.combat_state
            assert current is not None
            actor = participant(current, target)
            actor.conditions = apply_condition(actor.conditions, IRON_STANCE, source=target)
            await db_mutations.save_combat_state(state.combat_id, current.to_dict())

        await call("declare_phase", declarations=declarations)
        faces = [19, 17] if outside_reach else [19, 17, 16 if blocked else 1] if hostile else [19]
        with world.rolls({20: faces, 6: 1}):
            _, offer = await open_offer(call, "resolve_phase", kind="save", roller=pid)
            if hostile:
                await keep_original(call, offer)
                _, offer = await open_offer(call, "resolve_phase", kind="save", roller=target)
            pending = await reload()
            assert spatial_record(pending)["positions"][target] == origin
            assert participant(pending, target).family_marks.get("choir", {}).get("movement_round") is None
            if outside_reach:
                with world.rolls({20: 1, 6: 1}):
                    resumed = await keep_original(call, offer)
            else:
                resumed = await keep_original(call, offer)
        expected = origin if blocked else {**origin, "x": origin["x"] - 10}
        if outside_reach:
            assert "fate_offer" not in resumed
            [attack_packet] = [packet for packet in resumed["packets"] if packet.get("actor_id") == target]
            assert attack_packet["attack_resolved"] is False and attack_packet["moved_ft"] == 0
        elif hostile and not blocked:
            # The attack's own hold exposes the position before packet execution can move the guard.
            assert (resumed["fate_offer"]["roll_kind"], resumed["fate_offer"]["roller_id"]) == ("attack", target)
            assert spatial_record(await reload())["positions"][target] == expected
            with world.rolls({6: 1}):
                await keep_original(call, resumed["fate_offer"])
        saved = await reload()
        assert participant(saved, target).family_marks.get("choir", {}).get("movement_round") == pending.round_number
        assert spatial_record(saved)["positions"][target] == expected
        if blocked:
            [receipt] = [effect for packet in resumed["packets"] for effect in packet.get("turn_start_effects", [])]
            assert (receipt["effect"], receipt["movement_blocked"], receipt["moved_ft"]) == (
                "choir_approach",
                "Iron Stance",
                0,
            )
    finally:
        await db_mutations.delete_combat_state(state.combat_id)
