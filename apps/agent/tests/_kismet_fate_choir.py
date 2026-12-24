from _kismet_fate_fixtures import attack, defend, fate_combat_tools, game_tools, keep_original, seat_follower
from _patron_engine_fixtures import configure
from _unbound_path_fixtures import row
from acceptance._capstone_helpers import _build_state, _enemy, _player
from acceptance.test_kaelen_iron_resolve_capstone import required_player
from creature_combat_helpers import family_row
from sample_fixtures import published_payloads

import choir_encounter
import db_mutations
from ability_persistence import set_elective_equipped
from activate_tools import activate
from combat_init_participants import enemy_participant
from combat_turn import declare_phase, resolve_phase
from creature_combat_loader import load_creature_enemy
from db_mutations_concentration import update_player_concentration


async def choir_state(world, *, exposed=False):
    pid = world.ids[0]
    session = world.ctx.userdata
    catalog = await load_creature_enemy(family_row("choir")["id"], encounter_id="choir", enemy_id="choir", role="named")
    choir = enemy_participant(catalog, 10)
    choir.hp_current = choir.hp_max = 200
    state = _build_state(pid, pid, [choir])
    choir_encounter.initialize(state)
    if exposed:
        assert state.family_records.get("choir") is not None
        state.family_records["choir"]["phase"] = "exposed"
    session.combat_state = state
    return session, state, choir


async def aura_and_search(world):
    await seat_follower(world)
    pid = world.ids[0]
    session, state, choir = await choir_state(world)
    session.concentration.spell_id = "divine_bless"
    await update_player_concentration(pid, "divine_bless")
    call = game_tools(session, declare_phase, resolve_phase, activate)
    try:
        await call(
            "declare_phase",
            declarations=[
                {"kind": "interact", "actor_id": pid, "action": "choir_search_arcana"},
                defend(choir.id),
            ],
        )
        with world.rolls({20: [9, 20]}):
            aura = (await call("resolve_phase"))["fate_offer"]
            assert aura["roll_kind"] == "save" and aura["die"] == 9
            assert not [e for e in published_payloads(session.room) if e.get("roll_type") == "choir_aura"]
            assert session.concentration.spell_id == "divine_bless"
            search = (await keep_original(call, aura))["fate_offer"]
            assert search["roll_kind"] == "skill" and search["die"] == 20
            assert session.concentration.spell_id is None
            [packet] = [e for e in published_payloads(session.room) if e.get("roll_type") == "choir_aura"]
            assert (packet["roll"], packet["modifier"], packet["total"], packet["success"]) == (
                9,
                aura["total"] - 9,
                aura["total"],
                False,
            )
            assert session.combat_state.family_records["choir"]["phase"] == "search"
            result = await keep_original(call, search)

        assert result["choir"]["phase"] == "exposed"
        stored = await db_mutations.load_combat_state(state.combat_id)
        assert stored is not None and stored.family_records.get("choir") is not None
        assert stored.family_records["choir"]["aura_receipts"] == {pid: 1}
    finally:
        await db_mutations.delete_combat_state(state.combat_id)


async def shield_and_bolt(world):
    await seat_follower(world)
    pid = world.ids[0]
    session, state, choir = await choir_state(world, exposed=True)
    call = game_tools(session, declare_phase, resolve_phase, activate)
    try:
        await call(
            "declare_phase",
            declarations=[
                {**defend(pid), "kind": "ability", "action": "arcane_bolt", "targets": [choir.id]},
                defend(choir.id),
            ],
        )
        with world.rolls({20: [19, 20, 4, 4, 19]}):
            aura = (await call("resolve_phase"))["fate_offer"]
            shield = (await keep_original(call, aura))["fate_offer"]
            assert shield["roll_kind"] == "save" and shield["die"] == 20
            strike = (await keep_original(call, shield))["fate_offer"]
            assert strike["roll_kind"] == "attack" and strike["die"] == 19
            assert required_player(session.combat_state, choir.id).hp_current == 200
        with world.rolls({6: [1, 1, 2] * 2}):
            result = await keep_original(call, strike)

        assert result["packets"][0]["cast"]["damage_result"]["hit"]
        assert required_player(await db_mutations.load_combat_state(state.combat_id), choir.id).hp_current < 200
    finally:
        await db_mutations.delete_combat_state(state.combat_id)


async def hostile_condition_ability(world):
    from conditions import has_condition

    pid = world.ids[0]
    await seat_follower(world, archetype="warrior", level=8, stamina={"current": 20, "max": 20})
    ability_id = "warrior_unstoppable_charge"
    await set_elective_equipped(pid, ability_id, True)
    foe = _enemy(world.ids[1], 30)
    foe.type = "temporary_hollowed"
    state = _build_state(pid, pid, [foe])
    required_player(state, pid).attributes["strength"] = 16
    required_player(state, pid).level = 8
    from _kismet_marshal_rally_fixtures import pending

    pending(state, foe.id, "kismet-marshal")
    session = world.ctx.userdata
    call = fate_combat_tools(session, state)
    try:
        await call(
            "declare_phase",
            declarations=[
                {**defend(pid), "kind": "ability", "action": ability_id, "targets": [foe.id]},
                defend(foe.id),
            ],
        )
        with world.rolls({20: [8]}):
            offer = (await call("resolve_phase"))["fate_offer"]
            assert (offer["roller_id"], offer["total"]) == (foe.id, 8)
            assert not has_condition(required_player(session.combat_state, foe.id).conditions, "prone")
            charged = (await row(world, 0))["stamina"]["current"]
            assert charged < 20
            result = await keep_original(call, offer)

        assert result["packets"][0]["condition_inflicted"] == "prone"
        assert "rally_bonuses" not in result["packets"][0]
        saved = await db_mutations.load_combat_state(state.combat_id)
        assert saved is not None and saved.encounter_facts["rally_pending"] == {"kismet-marshal": foe.id}
        assert (await row(world, 0))["stamina"]["current"] == charged
    finally:
        await db_mutations.delete_combat_state(state.combat_id)


async def melody(world, save_succeeds, countercharm, *, expects_advantage: bool | None = None) -> None:
    from contextlib import nullcontext

    import pytest
    from livekit.agents.llm import ToolError
    from test_kindra_gift import _live_party
    from voice_condition_fixtures import place_actors

    from conditions import has_condition

    await seat_follower(world)
    await configure(world, "none", "bard", index=1)
    pid, bard = world.ids
    session, state, choir = await choir_state(world)
    lifecycle = _live_party(session, *world.ids) if countercharm else None

    def acting(player_id):
        return (
            session._bind_authenticated_actor(player_id, 1, lifecycle.require_authorized)
            if lifecycle
            else nullcontext()
        )

    if countercharm:
        reactor = _player(bard)
        reactor.level, reactor.reaction_ids, reactor.has_reaction_ability = 5, ["bard_countercharm"], True
        state.participants.append(reactor)
        state.initiative_order.append(bard)
        place_actors(state)
    call = game_tools(session, declare_phase, resolve_phase, activate)
    if expects_advantage is None:
        expects_advantage = countercharm
    aura_dice = [19] * (2 if countercharm else 1)
    # A repeated low face lets both failed-save cases distinguish advantage in the receipt.
    melody_dice: int | list[int] = 8
    if save_succeeds:
        melody_dice = [20, 8] if expects_advantage else [20]
    try:
        await call(
            "declare_phase",
            declarations=[
                defend(pid),
                {**defend(choir.id), "kind": "ability", "action": "Stolen Melody", "targets": [pid]},
                *([defend(bard)] if countercharm else []),
            ],
        )
        with world.rolls({20: aura_dice}):
            aura = (await call("resolve_phase"))["fate_offer"]
            with acting(pid):
                await keep_original(call, aura)
        with world.rolls({20: melody_dice}):
            held = await call("resolve_phase")
            if countercharm:
                assert held["next"]["waiting_on"]["stage"] == "pre_roll"
                with acting(bard):
                    await call("activate", id="bard_countercharm")
                held = await call("resolve_phase")
                assert not [
                    packet for packet in held.get("packets", []) if packet.get("declaration_type") == "reaction"
                ]
            offer = held["fate_offer"]
            assert offer["roller_id"] == pid and offer["roll_kind"] == "save"

            assert required_player(session.combat_state, choir.id).action_ledger["stolen melody"]["remaining"] == 0
        with world.rolls({4: [] if save_succeeds else [3], 6: [3]}), acting(pid):
            result = await keep_original(call, offer)
        reactions = [packet for packet in result["packets"] if packet.get("declaration_type") == "reaction"]
        assert [packet["mechanical_effect"] for packet in reactions] == (
            ["save_advantage" if expects_advantage else None] if countercharm else []
        )
        assert result["packets"][-1]["save_success"] is save_succeeds

        target = required_player(session.combat_state, pid)
        assert has_condition(target.conditions, "charmed") is not save_succeeds
        with acting(pid), pytest.raises(ToolError, match="current Fate"):
            await keep_original(call, offer)
    finally:
        if lifecycle:
            await lifecycle.aclose()
        await db_mutations.delete_combat_state(state.combat_id)


async def hostile_aura_reload(world):
    from sample_fixtures import make_context
    from voice_condition_fixtures import place_actors

    await seat_follower(world)
    pid = world.ids[0]
    session, state, choir = await choir_state(world)
    guard = _enemy("guard", 30)
    state.participants.append(guard)
    state.initiative_order.append(guard.id)
    place_actors(state)
    call = game_tools(session, declare_phase, resolve_phase, activate)
    try:
        await call("declare_phase", declarations=[defend(pid), defend(choir.id), defend(guard.id)])
        with world.rolls({20: [19, 17]}):
            ally = (await call("resolve_phase"))["fate_offer"]
            await keep_original(call, ally)
            hostile = (await call("resolve_phase"))["fate_offer"]
            assert hostile["roller_id"] == guard.id and hostile["die"] == 17
            assert session.combat_state is not None and session.combat_state.family_records.get("choir") is not None
            assert session.combat_state.family_records["choir"]["aura_receipts"] == {pid: 1}
            fresh = make_context(player_id=pid).userdata
            fresh.combat_state = await db_mutations.load_combat_state(state.combat_id)
            done = await game_tools(fresh, resolve_phase)("resolve_phase")

        assert done["round"] == 2 and "fate_offer" not in done
        stored = await db_mutations.load_combat_state(state.combat_id)
        assert stored is not None and stored.family_records.get("choir") is not None
        assert stored.family_records["choir"]["aura_receipts"] == {pid: 1, guard.id: 1}
    finally:
        await db_mutations.delete_combat_state(state.combat_id)


async def area_across_reload(world):
    from sample_fixtures import make_context, published_payloads
    from voice_condition_fixtures import place_actors

    from check_tools import check
    from conditions import has_condition

    host, guest = world.ids
    await seat_follower(world, hp={"current": 100, "max": 100})
    await configure(world, "kindra", "mage", index=1, hp={"current": 100, "max": 100})
    catalog = await load_creature_enemy(family_row("choir")["id"], encounter_id="choir", enemy_id="choir", role="named")
    choir = enemy_participant(catalog, 10)
    choir.hp_current = choir.hp_max = 200
    state = _build_state(host, host, [choir])
    companion = _player("ally_companion")
    companion.type = "companion"
    state.participants[1:1] = [_player(guest), companion]
    target_ids = [host, guest, companion.id, choir.id]
    area_ids = target_ids[:3]
    state.initiative_order = target_ids
    place_actors(state)
    session = world.ctx.userdata
    session.combat_state = state
    session.concentration.spell_id = "divine_bless"
    await update_player_concentration(host, "divine_bless")
    call = game_tools(session, declare_phase, resolve_phase, activate, check)

    def hp(current):
        return [required_player(current, pid).hp_current for pid in target_ids]

    try:
        await call(
            "declare_phase",
            declarations=[
                defend(host),
                defend(guest),
                defend(companion.id),
                {**attack(choir.id, host), "action": "Cacophony"},
            ],
        )
        await call("resolve_phase")
        before = hp(session.combat_state)
        with world.rolls({20: [7, 19, 15, 8, 20], 8: [2] * 12}):
            first = (await call("resolve_phase"))["fate_offer"]
            assert first["roller_id"] == host and hp(session.combat_state) == before
            nested = (await call("check", roll={"kind": "dice", "notation": "1d4"}))["fate_offer"]
            assert nested["roller_id"] == host and nested["die"] == 19 and nested["offer_id"] != first["offer_id"]
            assert session.concentration.spell_id == "divine_bless"
            assert not has_condition(required_player(session.combat_state, host).conditions, "stunned")
            second = (await call("activate", id="kismet_fates_thread", offer_id=nested["offer_id"], keep="original"))[
                "fate_offer"
            ]
            assert second["roller_id"] == guest and second["offer_id"] != nested["offer_id"]
            assert hp(session.combat_state) == [before[0] - 8, *before[1:]]
            assert not any(e.get("roll_type") == "narrative" for e in published_payloads(session.room))
            fresh = make_context(player_id=host, party_member_ids=[guest], room=session.room).userdata
            fresh.combat_state = await db_mutations.load_combat_state(state.combat_id)
            restored = game_tools(fresh, resolve_phase, activate)
            third = (await restored("resolve_phase"))["fate_offer"]
            assert third["roller_id"] == companion.id
            await restored("activate", id="kismet_fates_thread", offer_id=third["offer_id"])
            result = await restored("activate", id="kismet_fates_thread", offer_id=third["offer_id"], keep="reroll")

        assert [target["target_id"] for target in result["packets"][0]["targets"]] == area_ids
        assert hp(fresh.combat_state) == [initial - loss for initial, loss in zip(before, [8, 8, 4, 0], strict=True)]
        source = required_player(fresh.combat_state, choir.id)
        assert source.action_ledger["cacophony"]["remaining"] == 0
        assert not has_condition(source.conditions, "deafened") and not has_condition(source.conditions, "stunned")
        assert [
            entry["roll"] for entry in published_payloads(session.room) if entry.get("roll_type") == "saving_throw"
        ] == [
            7,
            15,
            20,
        ]
        assert has_condition(required_player(fresh.combat_state, guest).conditions, "stunned")
    finally:
        await db_mutations.delete_combat_state(state.combat_id)
