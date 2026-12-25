# proof-family: combat
import copy
import json
from unittest.mock import patch

import pytest
from acceptance._capstone_helpers import _d20, _resolve_round
from acceptance._catalog_cutover_helpers import started as started
from acceptance.combat_harness_helpers import mock_combat_agent_factory as mock_combat_agent_factory
from acceptance.test_catalog_action_runtime import runtime as runtime
from combat._helpers import save_result

import combat_turn
import db_mutations
from declaration_payloads import AbilityDecl, DefendDecl, InteractDecl
from spell_voice_rules import is_silenced

pytestmark = pytest.mark.pack_acceptance


async def choir(runtime):
    return await runtime("hollow_choir", None)


async def declare_silence(ctx, pid, eid):
    result = json.loads(
        await combat_turn.declare_phase(
            ctx,
            [
                DefendDecl(reshape=[], kind="defend", actor_id=pid),
                AbilityDecl(kind="ability", actor_id=eid, action="Silence Void", targets=[pid], argument_type=""),
            ],
        )
    )
    roster = next(p for p in result["participants"] if p["id"] == eid)
    action = next(a for a in roster["executable_actions"] if a["id"] == "Silence Void")
    assert action["available"] and action["declaration_type"] == "ability"
    return result


async def reload(ctx):
    state = await db_mutations.load_combat_state(ctx.userdata.combat_state.combat_id)
    assert state is not None
    assert state.to_dict() == ctx.userdata.combat_state.to_dict()
    ctx.userdata.combat_state = state
    return state


async def test_silence_production_expiry_transaction_rollback(runtime):
    ctx, pid, eid = await choir(runtime)
    await declare_silence(ctx, pid, eid)
    before = copy.deepcopy(ctx.userdata.combat_state.to_dict())
    emitted = ctx.userdata.room.local_participant.publish_data.call_count
    original = db_mutations.save_combat_state

    async def fail_after_write(*args, **kwargs):
        await original(*args, **kwargs)
        raise RuntimeError("injected silence persistence failure")

    with patch("db_mutations.save_combat_state", side_effect=fail_after_write):
        with pytest.raises(RuntimeError, match="injected silence persistence failure"):
            await _resolve_round(ctx)
    assert ctx.userdata.combat_state.to_dict() == before
    assert (await reload(ctx)).to_dict() == before
    assert ctx.userdata.room.local_participant.publish_data.call_count == emitted
    await _resolve_round(ctx)
    state = await reload(ctx)
    assert state.round_number == 2 and is_silenced(state, pid)
    actor = state.get_participant(eid)
    assert actor is not None
    assert actor.action_ledger["silence void"]["remaining"] == 0
    effect = next(iter(state.family_records["choir"]["silences"].values()))
    assert effect["expires_round"] == 5
    for round_number in (3, 4):
        await combat_turn.declare_phase(ctx, [DefendDecl(reshape=[], kind="defend", actor_id=pid)])
        await _resolve_round(ctx)
        state = await reload(ctx)
        assert state.round_number == round_number and is_silenced(state, pid)
    await combat_turn.declare_phase(ctx, [DefendDecl(reshape=[], kind="defend", actor_id=pid)])
    before = copy.deepcopy(ctx.userdata.combat_state.to_dict())
    with patch("db_mutations.save_combat_state", side_effect=fail_after_write):
        with pytest.raises(RuntimeError, match="injected silence persistence failure"):
            await _resolve_round(ctx)
    assert (await reload(ctx)).to_dict() == before
    assert is_silenced(ctx.userdata.combat_state, pid)
    await _resolve_round(ctx)
    state = await reload(ctx)
    assert state.round_number == 5 and not is_silenced(state, pid)
    assert state.spatial is not None
    assert state.family_records["choir"]["silences"] == {} and state.spatial["locations"] == {}


@pytest.mark.parametrize("success", [False, True])
async def test_shield_real_cast_transaction_replay(runtime, success):

    from acceptance.seeds import seed_player_with_pools

    import db
    import db_queries
    import spell_casting

    ctx, pid, eid = await choir(runtime)
    pool = await db.get_pool()
    await seed_player_with_pools(pool, player_id=pid, class_="mage", known_spells=("arcane_magic_missile",))
    import choir_encounter

    facts = await choir_encounter.facts(ctx.userdata.combat_state)
    assert facts is not None
    action = facts["search_actions"][1]
    await combat_turn._declare_phase_impl(ctx, {pid: action, eid: {"type": "defend"}})
    with patch("check_resolution.dice_roll", return_value=_d20(20)):
        await _resolve_round(ctx)
    await combat_turn.declare_phase(
        ctx, [AbilityDecl(kind="ability", actor_id=pid, action="arcane_magic_missile", targets=[eid], argument_type="")]
    )
    before = copy.deepcopy(ctx.userdata.combat_state.to_dict())
    player_before = await db_queries.get_player(pid)
    original = db_mutations.save_combat_state

    async def fail_after_write(*args, **kwargs):
        await original(*args, **kwargs)
        raise RuntimeError("injected Shield save failure")

    with (
        patch(
            "check_resolution_save.roll_participant_save",
            return_value=save_result(success),
        ),
        patch("db_mutations.save_combat_state", side_effect=fail_after_write),
    ):
        with pytest.raises(RuntimeError, match="injected Shield save failure"):
            await _resolve_round(ctx)
    assert (await reload(ctx)).to_dict() == before
    assert await db_queries.get_player(pid) == player_before
    with (
        patch(
            "check_resolution_save.roll_participant_save",
            return_value=save_result(success),
        ) as saves,
        patch("spell_casting._resolve_cast", wraps=spell_casting._resolve_cast) as casts,
    ):
        result = await _resolve_round(ctx)
    assert casts.call_count == 1
    assert sum(call.args[2] == 16 for call in saves.call_args_list) == 1
    assert sum(call.args[2] == 15 for call in saves.call_args_list) == 1
    state = await reload(ctx)
    target_id = eid if success else pid
    # Bless now targets only allies, so a hostile verbal spell carries the Shield redirect.
    [hit] = result["packets"][0]["cast"]["damage_results"]
    assert hit["target_id"] == target_id and hit["damage"] > 0
    assert next(p for p in state.participants if p.id == target_id).hp_current == hit["target_hp_current"]
    player_after = await db_queries.get_player(pid)
    assert player_before is not None and player_after is not None
    assert player_after["focus"]["current"] == player_before["focus"]["current"] - 2


async def test_choir_public_actions_hold_reload(runtime):
    from types import SimpleNamespace

    from acceptance.seeds import seed_player_with_pools

    import db
    from combat_init import class_reaction_ids

    ctx, pid, eid = await choir(runtime)
    pool = await db.get_pool()
    # Thought Shield answers any action that targets the whisper (Sidestep answers only melee attacks).
    await seed_player_with_pools(pool, player_id=pid, class_="whisper")
    player = ctx.userdata.combat_state.get_participant(pid)
    assert player is not None
    player.reaction_ids = class_reaction_ids("whisper", player.level)
    assert player.reaction_ids
    player.has_reaction_ability = True
    await combat_turn.declare_phase(
        ctx,
        [
            DefendDecl(reshape=[], kind="defend", actor_id=pid),
            AbilityDecl(kind="ability", actor_id=eid, action="Stolen Melody", targets=[pid], argument_type=""),
        ],
    )
    with (
        patch("check_resolution_save.roll_participant_save", return_value=save_result(False)) as saves,
        patch("combat_recharge.roll", return_value=SimpleNamespace(total=4)),
    ):
        raw = await combat_turn._resolve_phase_impl(ctx)
        assert isinstance(raw, str)
        response = json.loads(raw)
        if response["next"]["waiting_on"] is None:
            raw = await combat_turn._resolve_phase_impl(ctx)
            assert isinstance(raw, str)
            response = json.loads(raw)
        assert response["next"]["waiting_on"] is not None
        assert [r["id"] for r in response["next"]["waiting_on"]["reactions"]] == ["whisper_thought_shield"]
        assert all(call.args[2] == 15 for call in saves.call_args_list)
        state = await reload(ctx)
        held_actor = state.get_participant(eid)
        assert held_actor is not None and held_actor.action_ledger["stolen melody"]["remaining"] == 1
        await _resolve_round(ctx)
        assert sum(call.args[2] == 20 for call in saves.call_args_list) == 1
        assert sum(call.args[2] == 15 for call in saves.call_args_list) == 1
    state = await reload(ctx)
    actor = state.get_participant(eid)
    assert actor is not None and actor.action_ledger["stolen melody"]["remaining"] == 0
    target = state.get_participant(pid)
    assert target is not None
    charm = next(c for c in target.conditions if c["type"] == "charmed")
    assert charm["source"] == eid and charm["choir_melody"] is True


async def test_choir_concurrent_searches_preserve_first_discovery(started, rolls):
    from uuid import uuid4

    from acceptance.seeds import seed_player_with_pools

    import combat_end
    import db
    import db_queries
    import mode_tools
    from choir_encounter import facts as ctx_choir_facts
    from combat_phase import resolution_sort_key
    from party_state import PartyState

    ctx, _ = await started("hollow_choir", player_class="cleric")
    await combat_end._end_combat_impl(ctx, "fled")
    other = "choir_search_" + uuid4().hex
    pool = await db.get_pool()
    await seed_player_with_pools(pool, player_id=other, class_="cleric", known_spells=("divine_bless",))
    ctx.userdata.party.members.extend(PartyState.solo(other).members)
    try:
        await mode_tools._enter_mode_impl(ctx, "combat", "hollow_choir", "voices")
        state = ctx.userdata.combat_state
        first, second = sorted(
            (actor for actor in state.participants if actor.is_ally), key=resolution_sort_key, reverse=True
        )
        source = state.family_records["choir"]["owner_id"]
        origin = state.spatial["positions"][source]
        starting_position = {**origin, "x": origin["x"] + 50}
        state.spatial["positions"][second.id] = starting_position
        second.attributes["wisdom"] = 1
        await pool.execute(
            """UPDATE players SET data = jsonb_set(data, '{attributes,intelligence}', '30') WHERE player_id=$1""",
            first.id,
        )
        await db_mutations.save_combat_state(state.combat_id, state.to_dict())
        await combat_turn.declare_phase(
            ctx,
            [
                AbilityDecl(
                    kind="ability", actor_id=second.id, action="divine_bless", targets=[second.id], argument_type=""
                ),
                AbilityDecl(
                    kind="ability", actor_id=source, action="Stolen Melody", targets=[second.id], argument_type=""
                ),
            ],
        )
        with rolls({20: [20, 20, 1], 4: 4, 6: 1}):
            await _resolve_round(ctx)
        state = await reload(ctx)
        player = await db_queries.get_player(second.id)
        assert player is not None and player["concentration"]["spell_id"] == "divine_bless"
        charmed = state.get_participant(second.id)
        assert charmed is not None and any(condition.get("choir_melody") for condition in charmed.conditions)
        facts = await ctx_choir_facts(state)
        assert facts is not None
        search = next(action for action in facts["search_actions"] if action["skill"] == "arcana")
        await combat_turn.declare_phase(
            ctx,
            [InteractDecl(kind="interact", actor_id=actor.id, action=search["action"]) for actor in (first, second)],
        )
        with rolls({20: 10, 4: 1, 6: 1}):
            result = await _resolve_round(ctx)
        searches = [packet for packet in result["packets"] if packet["actor_id"] in (first.id, second.id)]
        assert [packet["resolved"] for packet in searches] == [True, False]
        assert searches[1]["reason"] == "The Choir search was already completed"
        assert ctx.userdata.combat_state.family_records["choir"]["phase"] == "exposed"
        saved = await db_mutations.load_combat_state(state.combat_id)
        assert saved is not None and saved.family_records.get("choir") is not None
        assert saved.family_records["choir"]["phase"] == "exposed"
        moved = saved.get_participant(second.id)
        assert moved is not None and moved.family_marks.get("choir", {}).get("movement_round") == state.round_number
        assert saved.spatial is not None and saved.spatial["positions"][second.id] != starting_position
        player = await db_queries.get_player(second.id)
        assert player is not None and player["concentration"]["spell_id"] is None
    finally:
        await pool.execute("DELETE FROM players WHERE player_id = $1", other)


async def test_omitted_ally_still_makes_the_choir_aura_save(started):
    ctx, _ = await started("hollow_choir", companion="companion_kael")
    state = ctx.userdata.combat_state
    pid = ctx.userdata.player_id
    companion = ctx.userdata.companion.id
    await combat_turn.declare_phase(ctx, [DefendDecl(reshape=[], kind="defend", actor_id=pid)])
    await reload(ctx)
    with patch("check_resolution.dice_roll", return_value=_d20(20)):
        await combat_turn.resolve_phase(ctx)
    state = await reload(ctx)
    assert state.family_records.get("choir") is not None
    receipts = state.family_records["choir"]["aura_receipts"]
    assert receipts[pid] == receipts[companion] == state.round_number
    events = [json.loads(call.args[0]) for call in ctx.userdata.room.local_participant.publish_data.call_args_list]
    assert sum(e.get("roll_type") == "choir_aura" for e in events) == 2


@pytest.fixture
async def choir_session(reset_db_pool):
    from acceptance.choir_harness import HOME
    from acceptance.gnasher_harness import GnasherHarness
    from acceptance.seeds import seed_player_with_pools

    fight = GnasherHarness()
    try:
        await fight.prepare((1,), companion=None, location=HOME)
        await seed_player_with_pools(
            fight.pool,
            player_id=fight.players[0],
            class_="mage",
            location_id=HOME,
            known_spells=("arcane_magic_missile", "arcane_frost_touch"),
        )
        scene = await fight.command("enter_location", {"location_id": HOME})
        result = await fight.command("enter_mode", {"mode": "combat", "encounter_id": scene["choir"]["encounter_id"]})
        yield fight, result
    finally:
        await fight.close()


async def test_choir_held_search_retains_its_saved_roll(choir_session, rolls):
    from acceptance.combat_harness_helpers import declare, fresh_session, set_favor
    from acceptance.test_bark_skin import keep_original

    fight, response = choir_session
    pid = fight.players[0]
    search = next(action for action in response["choir"]["search_actions"] if action["skill"] == "arcana")
    await set_favor(fight, "kismet", 40)
    await declare(fight, kind="interact", action=search["action"])
    with rolls({20: [20, 20]}):
        aura = (await fight.command("resolve_phase", {}))["fate_offer"]
        assert (aura["roller_id"], aura["roll_kind"], aura["die"]) == (pid, "save", 20)
        offer = (await keep_original(fight, aura))["fate_offer"]
    assert (offer["roller_id"], offer["roll_kind"], offer["die"]) == (pid, "skill", 20)
    pending = await fight.reload()
    stored = pending.ally_continuation["steps"]["choir_search"]["skill"]
    assert (stored["roll"], stored["dc"]) == (20, search["dc"])
    assert pending.family_records["choir"]["phase"] == "search"
    with rolls({}):
        await fresh_session(fight, pending)
        packets = await fight.drain()
    [receipt] = [packet for packet in packets if packet.get("action") == search["action"]]
    assert (receipt["resolved"], receipt["roll"], receipt["skill"], receipt["dc"]) == (
        True,
        20,
        search["skill"],
        search["dc"],
    )
    state = await fight.reload()
    assert state.ally_continuation is None
    assert state.family_records["choir"]["phase"] == "exposed"


@pytest.mark.parametrize("face", [1, 20])
async def test_harmonic_shield_lands_the_saved_cast_once_after_reconnect(choir_session, rolls, face):
    from acceptance.combat_harness_helpers import declare, fresh_session, set_favor
    from acceptance.test_bark_skin import keep_original
    from acceptance.test_still_anchors import spell

    import db_queries

    fight, response = choir_session
    pid = fight.players[0]
    search = next(action for action in response["choir"]["search_actions"] if action["skill"] == "arcana")
    await declare(fight, kind="interact", action=search["action"])
    with rolls({20: [20, 20]}):
        await fight.drain()
    state = await fight.reload()
    owner = next(actor.id for actor in state.participants if actor.creature_id == "hollow_choir")
    assert state.family_records["choir"]["phase"] == "exposed"
    await set_favor(fight, "kismet", 40)
    await declare(fight, **spell("arcane_magic_missile", owner))
    before = await db_queries.get_player(pid)
    with rolls({20: [20, face]}):
        aura = (await fight.command("resolve_phase", {}))["fate_offer"]
        assert (aura["roller_id"], aura["roll_kind"], aura["die"]) == (pid, "save", 20)
        offer = (await keep_original(fight, aura))["fate_offer"]
    assert (offer["roller_id"], offer["roll_kind"], offer["die"]) == (pid, "save", face)
    pending = await fight.reload()
    saved = pending.ally_continuation["steps"]["shield"][owner]["save"]
    assert (saved["roll"], saved["dc"], saved["success"]) == (face, 16, face == 20)
    assert await db_queries.get_player(pid) == before
    with rolls({4: 2, 20: 20 if face == 1 else 1}):
        await fresh_session(fight, pending)
        result = await fight.command("resolve_phase", {})
    assert "fate_offer" not in result
    [cast] = [packet["cast"] for packet in result["packets"] if packet.get("cast")]
    assert "harmonic_shield_saves" not in cast
    [hit] = cast["damage_results"]
    target = owner if face == 20 else pid
    assert hit["target_id"] == target and hit["damage"] > 0
    state = await fight.reload()
    assert state.get_participant(target).hp_current == hit["target_hp_current"]
    after = await db_queries.get_player(pid)
    assert before is not None and after is not None
    assert after["focus"]["current"] == before["focus"]["current"] - 2


async def test_melody_refuses_a_deafened_target(choir_session, rolls):
    from acceptance.combat_harness_helpers import declare, strike
    from acceptance.test_still_anchors import spell

    fight, _ = choir_session
    pid = fight.players[0]
    state = await fight.reload()
    owner = state.family_records["choir"]["owner_id"]
    await declare(fight, actor_id=owner, **strike(pid, action="Dissonant Chord"))
    with rolls({20: 12, 10: [1, 1]}):
        await fight.drain()
    state = await fight.reload()
    assert any(condition["type"] == "deafened" for condition in state.get_participant(pid).conditions)
    refusal = await declare(fight, actor_id=owner, error=True, **spell("Stolen Melody", pid))
    assert "Melody target cannot hear the voice" in refusal
    assert (await fight.reload()).to_dict() == state.to_dict()


@pytest.mark.parametrize("kind", ["maneuver", "touch"])
async def test_exposed_choir_still_rejects_unsupported_targeting(choir_session, rolls, kind):
    from acceptance.combat_harness_helpers import declare
    from acceptance.test_still_anchors import spell

    fight, response = choir_session
    search = next(action for action in response["choir"]["search_actions"] if action["skill"] == "arcana")
    await declare(fight, kind="interact", action=search["action"])
    with rolls({20: [20, 20]}):
        await fight.drain()
    state = await fight.reload()
    assert state.family_records["choir"]["phase"] == "exposed"
    owner = state.family_records["choir"]["owner_id"]
    if kind == "maneuver":
        refusal = await declare(fight, kind="maneuver", target_id=owner, error=True)
        assert "The Choir has no physical form to grapple, restrain or shove" in refusal
    else:
        refusal = await declare(fight, error=True, **spell("arcane_frost_touch", owner))
        assert "The Choir cannot be targeted by touch spells" in refusal
    assert (await fight.reload()).to_dict() == state.to_dict()
