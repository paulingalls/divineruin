"""Free round-wrap illusions and their public Investigation check."""

from __future__ import annotations

import json
from copy import deepcopy
from typing import TYPE_CHECKING, Unpack

from livekit.agents.llm import ToolError

import check_resolution
import check_skill
import combat_recharge
import condition_voice_rules
import conditions
import still_encounter
from combat_state import CombatState
from still_encounter import in_zone

if TYPE_CHECKING:
    from encounter_check_registry import DiscoveryDeps
    from session_data import SessionData

ID_PREFIX = "still_illusion_"


def generate(state):
    record = still_encounter.read_record(state)
    if record is None:
        return
    owner = state.get_participant(record["owner_id"])
    if still_encounter.dormant(owner) or owner.is_dead:
        return
    action = next((action for action in owner.action_pool if action.get("kind") == "illusion"), None)
    if action is None:
        return
    combat_recharge.initialize(owner, state.round_number)
    entry = owner.action_ledger[combat_recharge.action_key(action)]
    if entry["remaining"] == 0:
        return
    eligible = [
        actor_id
        for actor_id in state.initiative_order
        if (actor := state.get_participant(actor_id)).is_ally
        and not actor.is_dead
        and not actor.is_fallen
        and in_zone(state, owner, actor_id)
    ]
    if not eligible:
        record["illusion"] = None
        return
    target_id = eligible[state.round_number % len(eligible)]
    illusion_id = f"{ID_PREFIX}{state.round_number}"
    entry["remaining"] -= 1
    entry["round"] = state.round_number
    record["illusion"] = {
        "id": illusion_id,
        "target_id": target_id,
        "round": state.round_number,
        "seen_through": False,
        "narration": f"Voice a familiar sound or treasured memory for {state.get_participant(target_id).name} based on what they have shared.",
        "check": {
            "kind": "discover",
            "skill": action["check_skill"],
            "target": illusion_id,
            "hearing_only": False,
            "synergy_context": "none",
        },
        "dc": action["dc"],
    }


def validate(state, illusion):
    if illusion is None:
        return
    if (
        not isinstance(illusion, dict)
        or type(illusion.get("round")) is not int
        or not 1 <= illusion["round"] <= state.round_number
        or illusion.get("id") != f"{ID_PREFIX}{illusion['round']}"
        or not isinstance(illusion.get("target_id"), str)
        or (target := state.get_participant(illusion["target_id"])) is None
        or not target.is_ally
        or type(illusion.get("seen_through")) is not bool
        or not isinstance(illusion.get("narration"), str)
        or not illusion["narration"]
        or type(illusion.get("dc")) is not int
        or illusion["dc"] <= 0
        or not isinstance(illusion.get("check"), dict)
        or {"synergy_context": "none", **illusion["check"]}
        != {
            "kind": "discover",
            "skill": "investigation",
            "target": illusion["id"],
            "hearing_only": False,
            "synergy_context": "none",
        }
    ):
        raise ValueError("Invalid Still illusion")


def discovery_targets(state: CombatState | None) -> tuple[str, ...] | None:
    record = still_encounter.read_record(state)
    if record is None:
        return None
    return record["owner_id"], *record["anchor_ids"]


async def investigate(session: SessionData, skill: str, target: str, /, **deps: Unpack[DiscoveryDeps]) -> str:
    state = session.combat_state
    record = still_encounter.read_record(state)
    assert state is not None and record is not None
    illusion = record.get("illusion")
    if illusion is None or target != illusion["id"]:
        raise ToolError("That Still illusion is no longer present.")
    if skill != illusion["check"]["skill"]:
        raise ToolError("Use Investigation to see through the Still's illusion.")
    target_id = illusion["target_id"]
    actor = state.get_participant(target_id)
    assert actor is not None
    player_id = session.acting_player_id
    companion = actor.type == "companion" and player_id == session.primary_player_id
    if player_id != target_id and not companion:
        raise ToolError("Only the creature experiencing the Still illusion can investigate it.")
    if illusion["seen_through"]:
        return json.dumps({"target": target, "dc": illusion["dc"], "seen_through": True})

    working = deepcopy(state)
    async with deps["db_mod"].transaction() as conn:
        if companion:
            player = {"attributes": actor.attributes, "level": actor.level}
        else:
            player = await deps["queries"].get_player(player_id, conn=conn, for_update=True)
            if player is None:
                raise ToolError(f"Player {player_id!r} not found.")
        result = check_resolution.resolve_skill_check_dc(
            condition_voice_rules.roll_data(player, working, target_id),
            skill,
            illusion["dc"],
            discovery=True,
            synergy_context=deps["synergy_context"] if not companion else "none",
            player_id=player_id,
            in_combat=True,
            ally_present=session.allies_present_for(player_id),
            hearing_only=False,
            **await check_skill.skill_context(
                session, player, skill, player_id=target_id, conn=conn, combat_state=working
            ),
        )
        working_record = still_encounter.read_record(working)
        assert working_record is not None
        working_record["illusion"]["seen_through"] = result.success
        if result.consumed_conditions and not companion:
            await deps["conditions_mutations"].remove_player_conditions(
                player_id, result.consumed_conditions, conn=conn
            )
        actor = working.get_participant(target_id)
        assert actor is not None
        actor.conditions = conditions.remove_conditions(actor.conditions, result.consumed_conditions)
        await deps["mutations"].save_combat_state(working.combat_id, working.to_dict(), conn=conn)
    session.combat_state = working
    if not result.auto_fail:
        await deps["publish_roll"](session, result)
    return json.dumps(
        {
            "target": target,
            "skill": result.skill,
            "roll": result.roll,
            "modifier": result.modifier,
            "total": result.total,
            "dc": result.dc,
            "seen_through": result.success,
            **({"context_synergy": result.context_synergy} if result.context_synergy is not None else {}),
        }
    )
