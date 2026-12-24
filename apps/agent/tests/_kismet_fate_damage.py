import pytest
from _kismet_fate_fixtures import attack, defend, fate_combat_tools, fate_party, game_tools, seat_follower
from _patron_engine_fixtures import configure
from _unbound_path_fixtures import row
from acceptance._capstone_helpers import _build_state, _enemy, _player
from acceptance.test_kaelen_iron_resolve_capstone import required_player
from livekit.agents.llm import ToolError
from voice_condition_fixtures import place_actors

import db_mutations
from activate_tools import activate
from combat_end import end_combat
from combat_turn import declare_phase, resolve_phase
from conditions import apply_condition, has_condition
from creature_combat_loader import load_creature_enemy
from db_mutations_concentration import update_player_concentration
from session_data import SessionData


async def inner_fire(world, reload):
    await seat_follower(
        world, archetype="druid", race="draethar", hp={"current": 100, "max": 100}, stamina={"current": 10, "max": 10}
    )
    await configure(world, "none", "mage", index=1, race="draethar")
    pid, other = world.ids
    state = _build_state(pid, pid, [_enemy("foe", 30)])
    state.participants.append(_player(other))
    state.initiative_order.append(other)
    place_actors(state)
    session = world.ctx.userdata
    session.combat_state = state
    required_player(state, pid).level = 5
    call = game_tools(session, declare_phase, resolve_phase, activate)
    await call(
        "declare_phase",
        declarations=[
            {
                "kind": "ability",
                "actor_id": pid,
                "action": "druid_wild_shape",
                "targets": [],
                "argument_type": "grey_wolf",
            },
            defend(other),
            defend("foe"),
        ],
    )
    await call("resolve_phase")
    await call("resolve_phase")
    form = required_player(session.combat_state, pid).ability_states["wild_shape"]
    assert form["hp_current"] == 11
    form["hp_current"] = 2
    resonance_after = session.resonance.current - 3
    required_player(session.combat_state, pid).conditions = apply_condition(
        [], "blessed", source="divine_bless", sustaining_caster_id=pid
    )
    session.concentration.spell_id = "divine_bless"
    await update_player_concentration(pid, "divine_bless")
    facts = [{"actor_id": pid, "form_id": "grey_wolf", "reason": "beast_hp_depleted", "carryover_damage": 2}]
    try:
        with world.rolls({20: [8] if reload else [8, 19], 6: [4], 4: [1]}):
            held = await call("activate", id="draethar_inner_fire")
            offer = held["fate_offer"]
            assert offer["roller_id"] == pid and offer["roll_kind"] == "save" and offer["die"] == 8
            assert held["fire_damage"] == 4
            assert held["wild_shape_ended"] == facts
            assert (await row(world, 0))["hp"]["current"] == 98
            assert session.resonance.current == resonance_after and session.concentration.spell_id == "divine_bless"
            if reload:
                session = SessionData(player_id=pid, location_id=state.location_id)
                session.combat_state = await db_mutations.load_combat_state(state.combat_id)
                session.concentration.spell_id = "divine_bless"
                fresh = game_tools(session, activate, resolve_phase, end_combat)
                with pytest.raises(ToolError, match="spent"):
                    await fresh("activate", id="draethar_inner_fire")
                assert session.combat_state is not None
                held_save = session.combat_state.ability_records.get("draethar_inner_fire")
                assert held_save is not None
                second = SessionData(player_id=other, location_id=state.location_id)
                second.combat_state = await db_mutations.load_combat_state(state.combat_id)
                with pytest.raises(ToolError, match="resolve_phase"):
                    await game_tools(second, activate)("activate", id="draethar_inner_fire")
                stored = await db_mutations.load_combat_state(state.combat_id)
                assert stored is not None and stored.ability_records.get("draethar_inner_fire") == held_save
                with pytest.raises(ToolError, match="A combat roll is still held"):
                    await fresh("end_combat", outcome="fled")
                after_end = await db_mutations.load_combat_state(state.combat_id)
                assert after_end == stored
                result = await fresh("resolve_phase")
            else:
                args = {"id": "kismet_fates_thread", "offer_id": offer["offer_id"]}
                await call("activate", **args)
                result = await call("activate", **args, keep="reroll")

        assert result["fire_damage"] == 4 and result["wild_shape_ended"] == facts
        assert result["concentration_broken"] == ("divine_bless" if reload else None)
        stored = await db_mutations.load_combat_state(state.combat_id)
        assert stored is not None and stored.beat == "declaration"
        assert (await row(world, 0))["resonance"]["current"] == resonance_after
        restored = required_player(stored, pid)
        assert not restored.ability_states and restored.hp_current == (await row(world, 0))["hp"]["current"] == 98
        assert has_condition(required_player(stored, pid).conditions, "blessed") is not reload
    finally:
        await db_mutations.delete_combat_state(state.combat_id)


async def gnasher_turn_start(world):
    await seat_follower(world, hp={"current": 100, "max": 100})
    pid = world.ids[0]
    catalog = await load_creature_enemy("hollow_gnasher", encounter_id="maw", enemy_id="maw", role="standard")
    maw = _enemy("maw", 30)
    maw.creature_id = "hollow_gnasher"
    maw.turn_start_damage = catalog["turn_start_damage"]
    maw.action_pool = catalog["action_pool"]
    state = _build_state(pid, pid, [maw])
    player = required_player(state, pid)
    player.conditions = apply_condition([], "grappled", source=maw.id)
    session = world.ctx.userdata
    session.combat_state = state
    session.concentration.spell_id = "divine_bless"
    await update_player_concentration(pid, "divine_bless")
    call = game_tools(session, declare_phase, resolve_phase)
    try:
        await call("declare_phase", declarations=[defend(pid), defend(maw.id)])
        with world.rolls({20: [8], 6: [4]}):
            held = (await call("resolve_phase"))["fate_offer"]
            assert held["roller_id"] == pid and held["roll_kind"] == "save"
            assert required_player(session.combat_state, pid).hp_current == 96
            assert session.concentration.spell_id == "divine_bless"
            fresh = SessionData(player_id=pid, location_id=state.location_id)
            fresh.combat_state = await db_mutations.load_combat_state(state.combat_id)
            fresh.concentration.spell_id = "divine_bless"
            result = await game_tools(fresh, resolve_phase)("resolve_phase")

        automatic, defense = result["packets"]
        assert automatic["automatic"] and automatic["concentration_broken"] == "divine_bless"
        assert defense["actor_id"] == pid and defense["resolved"]
        assert (await row(world, 0))["hp"]["current"] == 96
    finally:
        await db_mutations.delete_combat_state(state.combat_id)


async def post_roll_window(world):
    await seat_follower(world, archetype="rogue", level=5, stamina={"current": 20, "max": 20})
    pid = world.ids[0]
    foe = _enemy("foe", 30)
    state = _build_state(pid, pid, [foe])
    player = required_player(state, pid)
    reaction = "rogue_uncanny_dodge"
    player.level = 5
    player.reaction_ids = [reaction]
    player.has_reaction_ability = True
    session = world.ctx.userdata
    session.combat_state = state
    try:
        async with fate_party(world) as lifecycle:
            call = game_tools(session, declare_phase, resolve_phase, activate)
            await call("declare_phase", declarations=[defend(pid), {**attack(foe.id, pid), "action": "Scimitar"}])
            await call("resolve_phase")
            with world.rolls({20: [19], 6: [6]}):
                held = (await call("resolve_phase"))["fate_offer"]
                assert held["roller_id"] == foe.id
                window = (await call("activate", id=reaction))["next"]["waiting_on"]
                assert window["stage"] == "post_roll" and "on_hit" in window["triggers"]
                assert (await row(world, 0))["stamina"]["current"] == 20
                assert required_player(session.combat_state, pid).hp_current == 100
                with session._bind_authenticated_actor(pid, 1, lifecycle.require_authorized):
                    await call("activate", id=reaction)
                result = await call("resolve_phase")

            blows = [packet for packet in result["packets"] if packet.get("attacker") == foe.name]
            assert [packet["damage"] for packet in blows] == [3]
            assert required_player(session.combat_state, pid).hp_current == 97
    finally:
        await db_mutations.delete_combat_state(state.combat_id)


async def hostile_multiattack_and_held_item(world, original, kept):
    from acceptance.test_inventory_taint import seed_stack

    await seat_follower(world, hp={"current": 100, "max": 100})
    pid = world.ids[0]
    item = "shortsword_basic"
    await seed_stack(world.pool, pid, item, 1, False, equipped=True, current_hits=10)
    catalog = await load_creature_enemy("hollow_gnasher", encounter_id="maw", enemy_id="maw", role="standard")
    maw = _enemy("maw", 30)
    maw.creature_id = "hollow_gnasher"
    maw.action_pool = catalog["action_pool"]
    maw.multiattack_sequence = catalog["multiattack_sequence"]
    assert maw.multiattack_sequence is not None
    strikes = [
        {"action": action, "target_id": pid, "held_item_id": item if action == "Dissolution Maw" else ""}
        for action in maw.multiattack_sequence["attacks"]
    ]
    state = _build_state(pid, pid, [maw])
    session = world.ctx.userdata
    call = fate_combat_tools(session, state)

    async def hits():
        return await world.pool.fetchval(
            "SELECT (data->>'current_hits')::int FROM player_inventory WHERE player_id=$1 AND item_id=$2", pid, item
        )

    def fate(offer, **kwargs):
        return call("activate", id="kismet_fates_thread", offer_id=offer["offer_id"], **kwargs)

    try:
        await call(
            "declare_phase",
            declarations=[
                defend(pid),
                {
                    "kind": "multiattack",
                    "actor_id": maw.id,
                    "action": maw.multiattack_sequence["name"],
                    "strikes": strikes,
                },
            ],
        )
        await call("resolve_phase")
        with world.rolls({20: [19, 18, original, kept], 8: [2], 6: [1, 1]}):
            one = (await call("resolve_phase"))["fate_offer"]
            first_id = session.combat_state.held_actions[0]["execution_id"]
            assert required_player(session.combat_state, pid).hp_current == 100
            two = (await fate(one, keep="original"))["fate_offer"]
            assert [one["die"], two["die"]] == [19, 18] and one["offer_id"] != two["offer_id"]
            assert session.combat_state.held_actions[0]["execution_id"] != first_id
            assert required_player(session.combat_state, pid).hp_current < 100
            rider = (await fate(two, keep="original"))["fate_offer"]
            after_hits = required_player(session.combat_state, pid).hp_current
            assert rider["roll_kind"] == "save" and rider["die"] == original and await hits() == 10
            await fate(rider)
        with world.rolls({4: [2]} if kept < 13 else {}):
            result = await fate(rider, keep="reroll")
            assert required_player(session.combat_state, pid).hp_current == after_hits
        packet = result["packets"][0]["durability_rider"]
        assert packet["save_roll"] == kept and packet["applied"] is (kept < 13)
        assert await hits() == (6 if kept < 13 else 10)

    finally:
        await world.pool.execute("DELETE FROM player_inventory WHERE player_id=$1 AND item_id=$2", pid, item)
        await db_mutations.delete_combat_state(state.combat_id)


async def ally_swings(world, target_hp):
    await seat_follower(world)
    pid = world.ids[0]
    foe = _enemy("foe", target_hp)
    state = _build_state(pid, pid, [foe])
    required_player(state, pid).enhancers = ["extra_attack"]
    session = world.ctx.userdata
    call = fate_combat_tools(session, state)

    def decline(offer):
        return call("activate", id="kismet_fates_thread", offer_id=offer["offer_id"], keep="original")

    try:
        await call("declare_phase", declarations=[attack(pid, foe.id), defend(foe.id)])
        with world.rolls({20: [19, 18] if target_hp > 8 else [19], 8: [4] * (3 if target_hp > 8 else 2)}):
            first = (await call("resolve_phase"))["fate_offer"]
            assert required_player(session.combat_state, foe.id).hp_current == target_hp
            result = await decline(first)
            if target_hp > 8:
                second = result["fate_offer"]
                assert second["die"] == 18 and second["offer_id"] != first["offer_id"]
                assert required_player(session.combat_state, foe.id).hp_current == target_hp - 8
                result = await decline(second)
                assert [(hit["roll"], hit["damage"]) for hit in result["packets"][0]["attacks"]] == [(19, 8), (18, 4)]
            else:
                assert "fate_offer" not in result

        assert required_player(session.combat_state, foe.id).hp_current == max(0, target_hp - 12)
    finally:
        await db_mutations.delete_combat_state(state.combat_id)


async def terminal_hostile_save(world):

    from check_tools import check

    await seat_follower(world, hp={"current": 100, "max": 100})
    pid = world.ids[0]
    foe = _enemy("foe", 30)
    state = _build_state(pid, pid, [foe])
    state.deescalated = True
    required_player(state, pid).conditions = apply_condition([], "frightened", source=foe.id, duration=3)
    session = world.ctx.userdata
    session.combat_state = state
    call = game_tools(session, declare_phase, resolve_phase, activate, check)
    try:
        await call("declare_phase", declarations=[defend(pid), {**attack(foe.id, pid), "action": "Scimitar"}])
        await call("resolve_phase")
        with world.rolls({20: [1]}):
            offer = (await call("resolve_phase"))["fate_offer"]
            _, result = await call("check", roll={"kind": "dice", "notation": "1d20"})

        assert result["outcome"] == "deescalated" and "notation" not in result
        assert session.combat_state is None
        assert await db_mutations.load_combat_state(state.combat_id) is None
        with pytest.raises(ToolError, match="current Fate"):
            await call("activate", id="kismet_fates_thread", offer_id=offer["offer_id"], keep="original")
    finally:
        await db_mutations.delete_combat_state(state.combat_id)
