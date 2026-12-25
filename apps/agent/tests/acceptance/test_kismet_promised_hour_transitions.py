# proof-family: magic
"""Promised Hour objectives settle through registered combat tools."""

from contextlib import nullcontext
from copy import deepcopy
from unittest.mock import patch

import pytest
from _kismet_fate_fixtures import attack, game_tools
from _patron_engine_fixtures import configure
from _unbound_path_fixtures import world as world
from acceptance._promised_hour_fixtures import manual_save, oath_record, promised_fight, select_oath, wrap
from acceptance.test_paladin_oath_swear import assert_refused, patch_player, stored, timed
from acceptance.test_valdris_oath_breach import dev_db_pool as dev_db_pool
from livekit.agents.llm import ToolError
from test_encounter_facts_damage import GOBLIN, OTHER, Fight, goblin_strike
from voice_condition_fixtures import participant, place_actors

import db
import db_mutations
import db_queries
from mode_tools import enter_mode
from oaths import TimedOath, receipt

# Exercises the lifecycle of Kismet's authored Promised Hour benefit.
pytestmark = pytest.mark.pack_acceptance


async def assert_change(f, result, oath, status, reason, round_number):
    record = await oath_record(f)
    assert record["status"] == status
    [change] = result["oath_changes"]
    assert (change["oath_id"], change["new_status"], change["reason"], change["round_number"]) == (
        oath["oath_id"],
        status,
        reason,
        round_number,
    )
    assert record["latest_state_change_event_id"] == change["event_id"] != oath["latest_state_change_event_id"]
    assert (record["round_number"], record["transition_round"]) == (2, round_number)
    return record


async def timed_selection(f: Fight) -> dict:
    offer = (await f.call("query_info", kind="combat"))["oath_choice"]
    return timed(offer, target=GOBLIN)


async def assert_encounter_oath_spent(f: Fight, original: dict, settled: dict) -> None:
    state = await f.reload()
    book = await stored(f.hero)
    assert book is not None
    assert await f.call("select", **original) == receipt(TimedOath.model_validate(settled))
    assert await stored(f.hero) == book

    next_choice = {"choice_id": f"oath_{f.hero}_timed_{state.combat_id}_{len(book['records'])}"}
    await assert_refused(
        f.session,
        "one Promised Hour oath may be sworn per encounter",
        **timed(next_choice, target=OTHER, deadline=state.round_number),
    )
    for kind in ("combat", "abilities"):
        assert (await f.call("query_info", kind=kind))["oath_choice"] is None


async def assert_next_encounter_offer(f: Fight, settled: dict) -> None:
    await f.call("end_combat", outcome="fled")
    await patch_player(f.hero, speed=30)
    await patch_player(f.ally, speed=30)
    enter = game_tools(f.session, enter_mode)
    agent, _ = await enter("enter_mode", mode="combat", encounter_id="ruins_gnasher_pair")
    state = f.session.combat_state
    try:
        assert state.combat_id != settled["combat_id"]
        assert state.encounter_id == "ruins_gnasher_pair"
        f.call = game_tools(f.session, agent=agent)
        offer = (await f.call("query_info", kind="combat"))["oath_choice"]
        assert offer is not None and offer["options"] == ["timed"]
        assert offer["combat_id"] == state.combat_id
        target = offer["eligible_targets"]["defeat_target"][0]
        registered = await f.call("select", **timed(offer, target=target, deadline=state.round_number))
        book = await stored(f.hero)
        assert book is not None
        original, new = book["records"]
        assert original == settled
        assert (new["id"], new["status"], new["combat_id"]) == (registered["oath_id"], "active", state.combat_id)
    finally:
        await db_mutations.delete_combat_state(state.combat_id)


@pytest.fixture
def mock_combat_agent_factory() -> None:
    return None


async def test_target_defeat_settles_with_attack(world) -> None:
    async with promised_fight(world, goblin_hp=4) as f:
        f.session.combat_state.encounter_id = "ruins_gnasher_pair"
        selection = await timed_selection(f)
        oath = await f.call("select", **selection)
        await f.round(roll_scope=world.rolls({}))
        await f.declare(attack(f.hero, GOBLIN))
        with world.rolls({20: [19], 8: [5]}):
            result = await f.call("resolve_phase")
        record = await assert_change(f, result, oath, "fulfilled", "target_defeated", 3)
        await f.reload()
        save = await manual_save(f, world.rolls)
        assert (save["total"], save["oath_timed"]["modifier"]) == (9, 0)
        assert "oath_changes" not in await wrap(f, world.rolls)
        assert await oath_record(f) == record
        await assert_encounter_oath_spent(f, selection, record)
        await assert_next_encounter_offer(f, record)


async def test_missed_deadline_has_no_penalty(world) -> None:
    async with promised_fight(world, goblin_hp=4) as f:
        selection = await timed_selection(f)
        oath = await f.call("select", **selection)
        before = await db_queries.get_player(f.hero)
        await f.round(roll_scope=world.rolls({}))
        await f.declare()
        result = await wrap(f, world.rolls)
        assert result["round"] == 4
        lapsed = await assert_change(f, result, oath, "lapsed", "deadline", 3)
        after = await db_queries.get_player(f.hero)
        assert before is not None and after is not None
        for key in ("divine_favor", "patron_gifts", "oath_session_id"):
            assert before.get(key) == after.get(key)
        save = await manual_save(f, world.rolls)
        assert (save["total"], save["oath_timed"]["modifier"]) == (9, 0)
        await f.declare(attack(f.hero, GOBLIN))
        with world.rolls({20: [19], 8: [5]}):
            result = await f.call("resolve_phase")
        assert "oath_changes" not in result
        assert await oath_record(f) == lapsed
        await assert_encounter_oath_spent(f, selection, lapsed)


async def test_death_save_due_at_deadline_uses_outgoing_round_once(world) -> None:
    async with promised_fight(world) as f:
        oath = await select_oath(f)
        await f.round(roll_scope=world.rolls({}))
        participant(f.session.combat_state, f.hero).hp_current = 4
        await f.declare(goblin_strike(GOBLIN, f.hero))
        result = await wrap(f, world.rolls, {20: [19], 6: [5]})
        assert result["round"] == 4 and result["death_saves_due"] == [f.hero]
        await assert_change(f, result, oath, "lapsed", "deadline", 3)

        await f.reload()
        with world.rolls({20: [9, 9]}):
            save = await f.call("request_death_save", player_id=f.hero)
            assert (save["round_number"], save["total"], save["success"]) == (3, 10, True)
            assert (save["oath_timed"]["oath_id"], save["oath_timed"]["modifier"]) == (oath["oath_id"], 1)

            await f.reload()
            save = await f.call("request_death_save", player_id=f.hero)
            assert (save["round_number"], save["total"], save["success"]) == (4, 9, False)
            assert save["oath_timed"]["modifier"] == 0


@pytest.mark.parametrize(
    ("objective", "ending", "status", "reason"),
    [
        ("defeat_target", "standalone", "lapsed", "encounter_ended"),
        ("defeat_target", "finishing_blow", "fulfilled", "target_defeated"),
        ("defeat_target", "other_foe", "lapsed", "encounter_ended"),
        ("keep_ally_standing", "finishing_blow", "fulfilled", "ally_stood"),
        ("keep_ally_standing", "standalone", "lapsed", "encounter_ended"),
    ],
)
async def test_terminal_receipt(world, objective, ending, status, reason) -> None:
    async with promised_fight(world, goblin_hp=4) as f:
        oath = await select_oath(f, objective=objective, target=f.ally if objective == "keep_ally_standing" else GOBLIN)
        if ending == "standalone":
            _, result = await f.call("end_combat", outcome="fled")
            await assert_change(f, result, oath, status, reason, 2)
        else:
            await f.round(roll_scope=world.rolls({}))
            state = f.session.combat_state
            victim = OTHER if ending == "other_foe" else GOBLIN
            participant(state, OTHER).hp_current = 4
            if ending == "other_foe":
                state.participants.remove(participant(state, GOBLIN))
                state.initiative_order.remove(GOBLIN)
                place_actors(state)
            else:
                lost = participant(state, OTHER)
                lost.hp_current = 0
                lost.is_fallen = True
                state.initiative_order.remove(OTHER)
            await f.declare(attack(f.hero, victim))
            with world.rolls({20: [19], 8: [5]}):
                attack_result = await f.call("resolve_phase")
            result = await wrap(f, world.rolls)
            if reason == "target_defeated":
                await assert_change(f, attack_result, oath, status, reason, 3)
                assert "oath_changes" not in result
            else:
                await assert_change(f, result, oath, status, reason, 3)
        assert await db_mutations.load_combat_state(f.combat_id) is None


@pytest.mark.parametrize("exclusion", ["past", "patron", "archetype", "encounter", "clause"])
async def test_save_exclusions(world, exclusion) -> None:
    async with promised_fight(world) as f:
        await select_oath(f)
        assert (await manual_save(f, world.rolls))["total"] == 10
        state = f.session.combat_state
        if exclusion == "past":
            state.round_number = 4
        elif exclusion == "patron":
            await configure(world, "thyra", "paladin")
        elif exclusion == "archetype":
            await configure(world, "kismet", "warrior")
        elif exclusion == "encounter":
            state.combat_id += "-different"
        with patch("oath_timed.has_engine_clause", return_value=False) if exclusion == "clause" else nullcontext():
            save = await manual_save(f, world.rolls)
        assert (save["total"], save["oath_timed"]["modifier"]) == (9, 0)


async def test_defeat_rolls_back_on_failed_combat_persist(world) -> None:
    async with promised_fight(world, goblin_hp=4) as f:
        oath = await select_oath(f)
        await f.declare(attack(f.hero, GOBLIN))
        original = deepcopy((await f.reload()).to_dict())
        before = await oath_record(f)
        with (
            patch("db_mutations.save_combat_state", side_effect=RuntimeError("persistence failed")),
            world.rolls({20: [19], 8: [5]}),
            pytest.raises((RuntimeError, ToolError), match="persistence failed"),
        ):
            await f.call("resolve_phase")
        assert await oath_record(f) == before
        assert (await f.reload()).to_dict() == original
        with world.rolls({20: [19], 8: [5]}):
            result = await f.call("resolve_phase")
        await assert_change(f, result, oath, "fulfilled", "target_defeated", 2)


async def test_defeat_leaves_an_oath_from_another_encounter_untouched(world) -> None:
    async with promised_fight(world, goblin_hp=4) as f:
        await select_oath(f)
        async with db.transaction() as conn:
            await conn.execute(
                "UPDATE players SET data = jsonb_set(data, '{oaths,records,0,combat_id}', to_jsonb($2::text))"
                " WHERE player_id = $1",
                f.hero,
                "earlier_encounter",
            )
        before = await oath_record(f)
        await f.declare(attack(f.hero, GOBLIN))
        with world.rolls({20: [19], 8: [5]}):
            await f.call("resolve_phase")
        assert await oath_record(f) == before


async def test_ally_fall_lapses_immediately(world) -> None:
    async with promised_fight(world, ally_hp=9) as f:
        oath = await select_oath(f, objective="keep_ally_standing", target=f.ally)
        await f.declare(goblin_strike(GOBLIN, f.ally))
        first = await wrap(f, world.rolls, {20: [19], 6: [5]})
        assert "oath_changes" not in first
        assert participant(await f.reload(), f.ally).hp_current == 4
        assert (await oath_record(f))["status"] == "active"
        await f.declare(goblin_strike(GOBLIN, f.ally))
        result = await wrap(f, world.rolls, {20: [19], 6: [5]})
        record = await assert_change(f, result, oath, "lapsed", "ally_fell", 3)
        assert participant(await f.reload(), f.ally).hp_current == 0
        assert (await manual_save(f, world.rolls))["total"] == 9
        assert await oath_record(f) == record


async def test_death_ward_prevents_the_zero_hp_fact(world) -> None:
    async with promised_fight(world) as f:
        await configure(world, "mortaen", "warrior", index=1)
        oath = await select_oath(f, objective="keep_ally_standing", target=f.ally, deadline=5)
        await f.declare(goblin_strike(GOBLIN, f.ally))
        first = await wrap(f, world.rolls, {20: [19], 6: [5]})
        assert any(packet.get("gift_triggered") == "Death Ward" for packet in first["packets"])
        assert participant(await f.reload(), f.ally).hp_current == 1
        assert (await oath_record(f))["status"] == "active"
        assert "oath_changes" not in first
        await f.declare(goblin_strike(GOBLIN, f.ally))
        await assert_change(f, await wrap(f, world.rolls, {20: [19], 6: [5]}), oath, "lapsed", "ally_fell", 3)


async def test_dawns_embrace_revives_after_lapse(world) -> None:
    async with promised_fight(world) as f:
        oath = await select_oath(f, objective="keep_ally_standing", target=f.ally)
        await configure(world, "orenthel", "paladin", divine_favor={"patron": "orenthel", "level": 90, "max": 100})
        await f.declare(goblin_strike(GOBLIN, f.ally))
        result = await wrap(f, world.rolls, {20: [19], 6: [5]})
        assert any(p.get("gift_triggered") == "Dawn's Embrace" for p in result["packets"])
        assert participant(await f.reload(), f.ally).hp_current > 0
        await assert_change(f, result, oath, "lapsed", "ally_fell", 2)


async def test_inner_fire_lapse_survives_same_round_revive(world) -> None:
    async with promised_fight(world) as f:
        await configure(world, "thyra", "warrior", index=1, race="draethar", hp={"current": 5, "max": 20})
        oath = await select_oath(f, objective="keep_ally_standing", target=f.ally)
        with (
            f.session._bind_authenticated_actor(f.ally, 1, lambda *_: None),
            world.rolls({6: [5]}),
        ):
            result = await f.call("activate", id="draethar_inner_fire")
        lapsed = await assert_change(f, result, oath, "lapsed", "ally_fell", 2)
        assert result["hp_remaining"] == 0
        with world.rolls({20: [20]}):
            save = await f.call("request_death_save", player_id=f.ally)
        assert save["revived"] is True
        assert f.session.combat_state.round_number == 2
        assert participant(await f.reload(), f.ally).hp_current == 1
        assert (await manual_save(f, world.rolls))["total"] == 9
        assert await oath_record(f) == lapsed


async def test_fortitude_is_not_a_defeat(world) -> None:
    async with promised_fight(world, goblin_hp=4) as f:
        goblin = participant(f.session.combat_state, GOBLIN)
        goblin.unholy_fortitude = {"save": "CON", "dc": 10, "increment": 5, "narration_cue": "It rises."}
        oath = await select_oath(f)
        await f.declare(attack(f.hero, GOBLIN))
        with world.rolls({20: [19, 16], 8: [5]}):
            result = await f.call("resolve_phase")
        assert next(p["unholy_fortitude"] for p in result["packets"] if "unholy_fortitude" in p)["success"]
        assert participant(await f.reload(), GOBLIN).hp_current == 1
        assert "oath_changes" not in result
        assert (await oath_record(f))["status"] == "active"
        await wrap(f, world.rolls)
        await f.declare(attack(f.hero, GOBLIN))
        with world.rolls({20: [19, 2], 8: [5]}):
            result = await f.call("resolve_phase")
        await assert_change(f, result, oath, "fulfilled", "target_defeated", 3)


@pytest.mark.parametrize("terminal", [False, True])
async def test_patron_damage_activation_returns_its_oath_change(world, terminal: bool) -> None:
    async with promised_fight(world, goblin_hp=4) as f:
        oath = await select_oath(f)
        state = f.session.combat_state
        state.terrain = "forest"
        if terminal:
            participant(state, OTHER).hp_current = 4
        await configure(world, "thyra", "warrior", index=1, divine_favor={"patron": "thyra", "level": 90, "max": 100})
        with (
            f.session._bind_authenticated_actor(f.ally, 1, lambda *_: None),
            world.rolls({8: [5, 5, 5]}),
        ):
            result = await f.call("activate", id="thyra_wildmothers_wrath")
        if terminal:
            _, result = result
            assert result["outcome"] == "victory"
        else:
            assert participant(await f.reload(), GOBLIN).hp_current == 0
        await assert_change(f, result, oath, "fulfilled", "target_defeated", 2)


async def test_unbound_ally_fall_does_not_lapse_the_oath(world) -> None:
    async with promised_fight(world) as f:
        oath = await select_oath(f, objective="keep_ally_standing", target=f.ally)
        participant(f.session.combat_state, f.hero).hp_current = 4
        await f.declare(goblin_strike(GOBLIN, f.hero))
        result = await wrap(f, world.rolls, {20: [19], 6: [5]})
        assert participant(await f.reload(), f.hero).hp_current == 0
        assert (await oath_record(f))["status"] == "active"
        assert "oath_changes" not in result
        await f.declare(goblin_strike(GOBLIN, f.ally))
        await assert_change(f, await wrap(f, world.rolls, {20: [19], 6: [5]}), oath, "lapsed", "ally_fell", 3)
