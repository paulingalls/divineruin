"""Persisted-state assertions for the representative Luna cases."""

from __future__ import annotations

import json
from typing import Any

from acceptance.strict_luna_scenarios import Scenario, _player_json, inventory_quantities
from livekit.agents.voice.run_result import FunctionCallOutputEvent

import db
import db_queries
import db_relationship_queries
import db_training

# An id no branch claims would be graded by nothing at all — a paid row that always passes.
STATE_BRANCHES = {
    "exploration.enter_location": "enter_location",
    "exploration.query_inventory": "query_inventory",
    "exploration.check_gather": "gather",
    "exploration.check_skill": "check_skill",
    "exploration.check_social": "check_social",
    "exploration.check_discover": "check_discover",
    "exploration.check_save": "check_save",
    "exploration.check_dice": "check_dice",
    "exploration.travel": "travel",
    "exploration.activate_self": "activate_cost",
    "exploration.activate_single": "activate_cost",
    "exploration.activate_multiple": "activate_cost",
    "exploration.enter_combat": "enter_combat",
    "exploration.conversation": "no_mutation",
    "combat.declare_multi_actor": "declared",
    "combat.resolve_phase": "resolved",
    "combat.activate_reaction": "reaction_spent",
    "combat.end_combat": "combat_cleared",
    "dispatch.query_training_programs": "query_unchanged",
    "dispatch.begin_physical_training": "training_started",
    "dispatch.begin_spell_training": "training_started",
    "dispatch.resolve_midpoint": "training_midpoint",
    "dispatch.conclude": "dispatch_concluded",
    "guided_scene.advance_beat": "guided_beat",
    "blacksmith.repair_item": "repair",
    "creation.set_choice": "creation_choice",
    "creation.finalize_character": "creation_finalized",
}


def state_branch(case_id: str) -> str:
    """Name the persisted-state branch a case id selects, refusing an ungraded id."""
    branch = STATE_BRANCHES.get(case_id)
    if branch is None:
        raise AssertionError(f"{case_id}: no persisted-state assertion is routed for this case")
    return branch


async def _existing_player(pool, player_id: str) -> dict[str, Any]:
    player = await _player_json(pool, player_id)
    assert player is not None, f"no persisted player row for {player_id}"
    return player


def successful_output(events: list[Any], call_id: str) -> str:
    matches = [e.item for e in events if isinstance(e, FunctionCallOutputEvent) and e.item.call_id == call_id]
    assert len(matches) == 1, f"expected one binder output for {call_id}, got {matches}"
    assert matches[0].is_error is False, f"tool binder rejected the call: {matches[0].output}"
    return matches[0].output


def assert_check_payload(case_id: str, payload: Any) -> None:
    assert isinstance(payload, dict), (case_id, payload)
    if case_id == "exploration.check_dice":
        assert payload["notation"] == "1d6", payload
        assert len(payload["rolls"]) == 1 and 1 <= payload["rolls"][0] <= 6, payload
        assert payload["dropped"] == [] and payload["total"] == payload["rolls"][0], payload
        return
    if case_id == "exploration.check_discover":
        assert payload["skill"] == "perception" and payload["target"] == "notice_board", payload
        assert payload["outcome"] == "discovered" and payload["element_id"] == "guild_notice_greyvale", payload
    elif case_id == "exploration.check_skill":
        assert payload["skill"] == "athletics", payload
    elif case_id == "exploration.check_social":
        assert payload["npc_id"] == "guildmaster_torin" and payload["skill"] == "persuasion", payload
        assert payload["disposition_shift"] > 0, payload
        assert payload["new_disposition"] != payload["previous_disposition"], payload
    elif case_id == "exploration.check_save":
        assert payload["save_type"] == "constitution" and payload["dc"] == 10, payload
    else:
        raise AssertionError(f"{case_id}: no check payload assertion")
    assert 1 <= payload["roll"] <= 20, payload
    if case_id == "exploration.check_discover":
        assert payload["total"] >= payload["dc"], payload
    else:
        assert payload["outcome"] == ("success" if payload["total"] >= payload["dc"] else "failure"), payload
    if case_id in {"exploration.check_skill", "exploration.check_save"}:
        assert payload["total"] == payload["roll"] + payload["modifier"], payload
        assert payload["margin"] == payload["total"] - payload["dc"], payload
    if case_id == "exploration.check_social":
        assert payload["margin"] == payload["total"] - payload["dc"], payload


async def assert_case(case_id: str, scenario: Scenario, events: list[Any], call: Any | None) -> None:
    branch = state_branch(case_id)
    pool = await db.get_pool()
    sd = scenario.session_data
    if call is None:
        assert await _player_json(pool, sd.player_id) == scenario.before["player"]
        return
    output = successful_output(events, call.call_id)
    payload: Any = json.loads(output) if output.strip().startswith(("{", "[")) else output

    if branch == "query_inventory":
        assert "Healing Potion" in output, output
        after_player = await _player_json(pool, sd.player_id)
        assert after_player == scenario.before["player"], (scenario.before["player"], after_player)
    elif branch == "gather":
        before = scenario.before["inventory"]
        after = await inventory_quantities(pool, sd.player_id)
        counts: dict[str, int] = {}
        for item_id in payload["materials"]:
            counts[item_id] = counts.get(item_id, 0) + 1
        # The whole changed set, not just the reported ids: a grant the payload never
        # named would otherwise land unseen.
        changed = {
            item_id: after.get(item_id, 0) - before.get(item_id, 0)
            for item_id in set(after) | set(before)
            if after.get(item_id, 0) != before.get(item_id, 0)
        }
        assert counts and changed == counts, (counts, changed)
    elif branch == "travel":
        assert (await _existing_player(pool, sd.player_id))["location_id"] == "greyvale_ruins_exterior"
    elif branch == "activate_cost":
        # {"stamina": 0, "focus": 0} is a truthy dict, so the pools themselves are the check.
        deducted = payload["deducted"]
        assert deducted["stamina"] or deducted["focus"], payload
        before_player = scenario.before["player"]
        after_player = await _existing_player(pool, sd.player_id)
        for name in ("stamina", "focus"):
            assert after_player[name]["current"] == before_player[name]["current"] - deducted[name], (
                name,
                before_player[name],
                after_player[name],
                deducted,
            )
    elif branch == "enter_combat":
        assert sd.combat_state is not None
        row = await pool.fetchrow("SELECT 1 FROM combat_instances WHERE combat_id = $1", sd.combat_state.combat_id)
        assert row is not None
    elif branch == "declared":
        row = await pool.fetchrow(
            "SELECT data FROM combat_instances WHERE combat_id = $1", scenario.before["combat_id"]
        )
        data = json.loads(row["data"])
        assert data["beat"] == "resolution"
        # The row's whole claim is that ONE call carried both actors; a player-only
        # declaration also reaches the resolution beat.
        assert set(data["pending_declarations"]) == {sd.player_id, "luna_enemy"}, data["pending_declarations"]
    elif branch == "resolved":
        row = await pool.fetchrow(
            "SELECT data FROM combat_instances WHERE combat_id = $1", scenario.before["combat_id"]
        )
        data = json.loads(row["data"])
        assert data["beat"] != "resolution", "the resolution beat was never consumed"
        assert (data["beat"], data["round_number"]) == (payload["beat"], payload["round"]), (data, payload)
    elif branch == "reaction_spent":
        assert sd.combat_state is not None and sd.combat_state.open_window is not None
        assert sd.combat_state.reactions_available[sd.player_id]["spent"] is True
        assert await _player_json(pool, sd.player_id) != scenario.before["player"]
    elif branch == "combat_cleared":
        row = await pool.fetchrow("SELECT 1 FROM combat_instances WHERE combat_id = $1", scenario.before["combat_id"])
        assert row is None and sd.combat_state is None
    elif branch == "training_started":
        rows = await db_training.get_player_training_activities(sd.player_id, conn=pool)
        assert len(rows) == 1 and rows[0]["state"] == "running_first_half", rows
        expected_program = {
            "dispatch.begin_physical_training": ("combat_basics", None),
            "dispatch.begin_spell_training": ("arcane_study", "arcane_elemental_burst"),
        }[case_id]
        started = rows[0]["data"]
        assert (started["program_id"], started.get("spell_id")) == expected_program, started
    elif branch == "training_midpoint":
        rows = await db_training.get_player_training_activities(sd.player_id, conn=pool)
        assert len(rows) == 1 and rows[0]["state"] == "running_second_half"
    elif branch == "dispatch_concluded":
        assert payload == {"status": "concluded_dispatch"}, payload
        assert sd.pre_dispatch_agent_type is None, sd.pre_dispatch_agent_type
        assert await _player_json(pool, sd.player_id) == scenario.before["player"]
    elif branch == "guided_beat":
        assert (
            await pool.fetchval(
                "SELECT outcome FROM public.scene_state WHERE player_id=$1 AND scene_id='opening'", sd.player_id
            )
            == "companion_meeting"
        )
    elif branch == "repair":
        item = next(
            row
            for row in await db_queries.get_player_inventory(sd.player_id, conn=pool)
            if row["id"] == "shortsword_basic"
        )
        assert item["slot_info"]["current_hits"] == payload["restored_to"]
        assert (await _existing_player(pool, sd.player_id))["gold"] < 100
    elif branch == "creation_choice":
        assert sd.creation_state is not None and sd.creation_state.race == "elari"
    elif branch == "creation_finalized":
        finalized = await _existing_player(pool, sd.player_id)
        assert (finalized["name"], finalized["race"], finalized["class"]) == ("Luna Vale", "human", "warrior"), (
            finalized
        )
        assert finalized["deity"] == finalized["divine_favor"]["patron"] == "kaelen"
    elif branch == "enter_location":
        assert payload["location"]["id"] == "accord_market_square", payload
        assert await _player_json(pool, sd.player_id) == scenario.before["player"]
    elif branch in {"check_skill", "check_social", "check_discover", "check_save", "check_dice"}:
        assert_check_payload(case_id, payload)
        after_player = await _player_json(pool, sd.player_id)
        if branch == "check_skill":
            row = await pool.fetchrow(
                "SELECT use_counter FROM skill_advancement WHERE player_id = $1 AND skill_id = 'athletics'",
                sd.player_id,
            )
            assert row is not None and row["use_counter"] == scenario.before["athletics_uses"] + 1
            assert after_player == scenario.before["player"]
        elif branch == "check_social":
            assert (
                await db_relationship_queries.get_npc_disposition("guildmaster_torin", sd.player_id, conn=pool)
                == payload["new_disposition"]
            )
            assert payload["new_disposition"] != scenario.before["disposition"]
            assert after_player == scenario.before["player"]
        elif branch == "check_discover":
            assert after_player is not None and after_player["flags"]["guild_notice_greyvale.discovered"] is True
            assert scenario.before["player"] is not None
            assert not scenario.before["player"].get("flags", {}).get("guild_notice_greyvale.discovered")
        else:
            assert after_player == scenario.before["player"]
    elif branch == "query_unchanged":
        assert payload and await _player_json(pool, sd.player_id) == scenario.before["player"]
    else:
        raise AssertionError(f"{case_id}: branch {branch!r} has no assertion body")
