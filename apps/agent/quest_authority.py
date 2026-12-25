"""Quest tools — quest progression and world effects."""

import logging
from collections.abc import Iterable
from dataclasses import dataclass

from livekit.agents.llm import ToolError

import aethos_clock
import combat_rewards
import db_activity_queries
import db_content_queries
import db_mutations
import db_mutations_divine
import db_queries
import db_quest_queries
import db_relationship_queries
import event_types as E
import milestones
import npc_presence
import progression_tools
from combat_events import EventSink
from companion_refusal import get_companion_refusal
from content_retirement import is_retired
from guidance_ladder import stage_target_location
from location_gates import opening_cues
from quest_admission import require_quest_start
from quest_path import project_quest, record_stage
from quest_world_effects import (
    COMPANION_SHARE,
    PendingOpenings,
    _apply_world_effects,
    decision_option,
    quests_for_player,
)
from session_data import SessionData
from skill_fate import SkillScope
from tool_support import _validate_id

logger = logging.getLogger("divineruin.tools")


@dataclass
class PendingQuest:
    response: dict
    events: list[tuple[str, dict]]
    notes: list[str]
    party_ids: tuple[str, ...]
    item_recipients: list[tuple[str, str]]
    xp: combat_rewards.XpGrant | None


async def _advance_one(
    session: SessionData,
    quest_id: str,
    new_stage_id: int,
    option_id: str | None = None,
    *,
    conn,
    mutations=db_mutations,
    queries=db_queries,
    quest_queries=db_quest_queries,
    relationship_queries=db_relationship_queries,
    content=db_content_queries,
    milestones_mod=milestones,
    activities=db_activity_queries,
    divine_mutations=db_mutations_divine,
    scope: SkillScope | None = None,
    engine_start: bool = False,
) -> tuple[PendingQuest, dict]:
    logger.info("update_quest called: quest_id=%s, new_stage_id=%d", quest_id, new_stage_id)
    _validate_id(quest_id, "quest_id")
    actor_id = scope.roller_id if scope else session.acting_player_id
    primary_id = scope.primary_id if scope else session.primary_player_id

    def validate():
        if scope is None:
            session.validate_acting_player(actor_id)
        else:
            scope.validate(session)

    rewards_applied = []
    item_recipients: list[tuple[str, str]] = []
    pending_events: list[tuple[str, dict]] = []
    outcome = None
    paid_ids: set[str] = set()
    xp_paid_ids: set[str] = set()
    favor_paid_ids: set[str] = set()
    pending_notes: list[str] = []
    pending_openings = PendingOpenings()

    validate()
    # Freeze the roster before awaits and lock quest rows in the same order in every session.
    party_ids = scope.party_ids if scope else tuple(sorted({primary_id} | set(session.party.member_ids)))
    party_quests = {
        pid: await quest_queries.get_player_quest(pid, quest_id, conn=conn, for_update=True) for pid in party_ids
    }
    player_quest = party_quests[primary_id]

    # A reseed can replace the quest while this command waits for the progress lock.
    quest = await content.get_quest(quest_id, uncached_conn=conn)
    if quest is None:
        raise ToolError(f"Quest '{quest_id}' not found.")

    if player_quest is None and (new_stage_id == 0 or is_retired(quest)):
        await require_quest_start(
            session, quest_id, quest, conn=conn, queries=queries, content=content, engine_start=engine_start
        )
    if is_retired(quest):
        party_quests = {pid: row for pid, row in party_quests.items() if row is not None}
        party_ids = tuple(party_quests)

    authored_quest = quest
    current_stage = -1
    if player_quest is not None:
        if player_quest.get("status") == "completed":
            raise ToolError(f"Cannot go backward. Quest '{quest_id}' is completed.")
        quest = project_quest(quest, player_quest, player_id=primary_id, quest_id=quest_id)
        current_stage = quest["current_stage"]

    stages = quest.get("stages", [])
    if new_stage_id < 0 or new_stage_id > len(stages):
        raise ToolError(
            f"Invalid stage {new_stage_id} for quest '{quest_id}'. Valid: 0-{len(stages)} ({len(stages)} completes)."
        )
    is_completion = new_stage_id == len(stages)

    if player_quest is None and new_stage_id != 0:
        raise ToolError("Must start quest at stage 0.")

    if new_stage_id <= current_stage:
        raise ToolError(f"Cannot go backward. Current stage: {current_stage}, requested: {new_stage_id}.")

    if new_stage_id > current_stage + 1:
        raise ToolError(
            f"Cannot skip stages. Current: {current_stage}, requested: {new_stage_id}, next valid: {current_stage + 1}."
        )

    condition = stages[current_stage].get("completion_conditions", {}) if current_stage >= 0 else {}
    new_stage = stages[new_stage_id] if not is_completion else {}
    new_condition = new_stage.get("completion_conditions", {})
    player = None
    if any(COMPANION_SHARE in entry.get("options", {}) for entry in (condition, new_condition)):
        player = await queries.get_player(actor_id, conn=conn)
    companion_refused = player is not None and get_companion_refusal(player) is not None
    selection = decision_option(condition, option_id, companion_refused=companion_refused)

    if new_condition.get("type") == "item_discovered":
        for pid in party_ids:
            await queries.get_player(pid, conn=conn, for_update=True)

    finished_id = None
    eligible_ids = []
    if current_stage >= 0:
        completing_stage = stages[current_stage]
        on_complete = completing_stage.get("on_complete", {})

        finished_id = completing_stage["id"]
        eligible_ids = [
            pid for pid in party_ids if finished_id not in (party_quests[pid] or {}).get("completed_stages", [])
        ]

        if selection is not None:
            await _apply_world_effects(
                selection["effects"],
                session,
                pending_events,
                conn=conn,
                mutations=mutations,
                relationship_queries=relationship_queries,
                content=content,
                pending_notes=pending_notes,
                pending_openings=pending_openings,
                party_ids=tuple(eligible_ids),
            )
            paid_ids.update(eligible_ids)

        xp_reward = on_complete.get("xp", 0)
        if xp_reward > 0:
            xp_sink = EventSink()
            outcome = await combat_rewards.distribute_xp(
                xp_reward,
                eligible_ids,
                recipient_id=actor_id,
                summary_player_id=primary_id,
                reason=f"Quest '{quest.get('name', quest_id)}' stage completed",
                mutations=mutations,
                queries=queries,
                conn=conn,
                channel=combat_rewards.RewardChannel(sink=xp_sink, room=None),
                milestones_mod=milestones_mod,
            )
            pending_events.extend((ev.event_type, ev.payload) for ev in xp_sink.captured)
            xp_paid_ids |= {ev.payload["player_id"] for ev in xp_sink.captured if ev.event_type == E.XP_AWARDED}
            paid_ids |= xp_paid_ids
            if outcome.xp_granted:
                rewards_applied.append({"type": "xp", "amount": outcome.xp_granted, "leveled_up": outcome.leveled_up})

        favor_reward = on_complete.get("favor", 0)
        if favor_reward > 0:
            for pid in eligible_ids:
                await queries.get_player(pid, conn=conn, for_update=True)
                favor_grant = await progression_tools._award_divine_favor_core(
                    player_id=pid,
                    amount=favor_reward,
                    reason=f"Quest '{quest.get('name', quest_id)}' stage completed",
                    conn=conn,
                    pending_events=pending_events,
                    mutations=divine_mutations,
                    activities=activities,
                )
                if favor_grant is not None:
                    favor_paid_ids.add(pid)
                    paid_ids.add(pid)
                if favor_grant is not None and pid == actor_id:
                    rewards_applied.append(
                        {
                            "type": "favor",
                            "amount": favor_grant.new_level - favor_grant.previous_level,
                            "patron": favor_grant.patron_id,
                            "new_level": favor_grant.new_level,
                        }
                    )

        if xp_reward > 0 and favor_reward > 0:
            for pid in sorted(paid_ids - (xp_paid_ids & favor_paid_ids)):
                logger.warning(
                    "Quest %s stage %d: %s was paid only %s but is marked fully paid — the other "
                    "reward is forfeit for this stage. Check the player's row.",
                    quest_id,
                    new_stage_id,
                    pid,
                    "XP" if pid in xp_paid_ids else "favor",
                )

        for item_reward in on_complete.get("rewards", []):
            item_id = item_reward.get("item") or item_reward.get("item_id")
            qty = item_reward.get("quantity", 1)
            if item_id:
                item = await content.get_item(item_id)
                item_name = item.get("name", item_id) if item else item_id
                for pid in eligible_ids:
                    await mutations.add_inventory_item(pid, item_id, qty, tainted=False, conn=conn)
                    item_recipients.append((pid, item_name))
                    paid_ids.add(pid)
                if actor_id in eligible_ids:
                    rewards_applied.append({"type": "item", "item_id": item_id, "quantity": qty})

        world_effects = on_complete.get("world_effects", [])
        if world_effects:
            await _apply_world_effects(
                world_effects,
                session,
                pending_events,
                conn=conn,
                mutations=mutations,
                relationship_queries=relationship_queries,
                content=content,
                pending_notes=pending_notes,
                pending_openings=pending_openings,
                party_ids=tuple(party_ids),
                actor_id=actor_id,
            )

    if not is_completion and player is not None:
        new_stage = quests_for_player(player, [quest])[0]["stages"][new_stage_id]
    validate()
    members: dict[str, dict] = {}
    member_stages: dict[str, dict] = {}
    for pid, previous in party_quests.items():
        if previous is None and pid not in paid_ids and pid != primary_id:
            continue
        data = record_stage(
            authored_quest,
            previous,
            player_id=pid,
            quest_id=quest_id,
            finished_id=finished_id,
            primary_next=None if is_completion else new_stage["id"],
        )
        if selection is not None and pid in eligible_ids:
            data["decisions"] = {**data.get("decisions", {}), condition["decision"]: option_id}
        if data != previous:
            await mutations.set_player_quest(pid, quest_id, data, conn=conn)
        place = data.get("stage_id")
        if previous is not None and place == previous.get("stage_id"):
            continue
        if place is None:
            members[pid] = {"completed": True}
        else:
            stage = await _own_stage(authored_quest, quest_id, place, pid, queries, conn)
            member_stages[pid] = stage
            members[pid] = {"stage_id": place, "objective": stage.get("objective", "")}

    npc_locations = await npc_presence.quest_npc_locations(member_stages.values(), aethos_clock.now(), conn=conn)
    for pid, stage in member_stages.items():
        if (target := stage_target_location(stage, npc_locations)) is not None:
            members[pid]["target_location_id"] = target

    quest_updated_payload: dict = {
        "quest_id": quest_id,
        "quest_name": quest.get("name", quest_id),
        "new_stage": new_stage_id,
        "objective": new_stage.get("objective", ""),
        "members": members,
    }
    if is_completion:
        quest_updated_payload["completed"] = True
    target_loc = members.get(primary_id, {}).get("target_location_id")
    if target_loc is not None:
        quest_updated_payload["target_location_id"] = target_loc
    pending_events.append((E.QUEST_UPDATED, quest_updated_payload))
    quest_name = quest.get("name", quest_id)
    response = {
        **opening_cues(list(pending_openings.lines.values())),
        "quest_id": quest_id,
        "quest_name": quest_name,
        "new_stage": new_stage_id,
        "objective": new_stage.get("objective", ""),
        "completed": is_completion,
        "rewards_applied": rewards_applied,
        "milestone_grants": outcome.milestone_grants if outcome else [],
        "attribute_increases": outcome.attribute_increases if outcome else [],
        "elective_choices": outcome.elective_choices if outcome else [],
        "specialization_fork": outcome.specialization_fork if outcome else False,
    }
    if current_stage >= 0 and (narrative_beat := on_complete.get("narrative_beat")):
        response["narrative_beat"] = narrative_beat
    if is_completion:
        for entry in quest.get("scene_graph", []):
            if current_stage in entry["stage_refs"]:
                scene = await content.get_scene(entry["scene_id"])
                if scene is None:
                    raise ValueError(f"Missing completion scene: {entry['scene_id']}")
                if scene.get("aftermath"):
                    response["narrative_beat"] = scene["aftermath"]
                break
    logger.info("update_quest result: %s → stage %d, %d rewards", quest_id, new_stage_id, len(rewards_applied))

    await _scene_transition(response, quest, current_stage, content)
    return PendingQuest(response, pending_events, pending_notes, tuple(party_ids), item_recipients, outcome), quest


async def _own_stage(quest: dict, quest_id: str, stage_id: str, player_id: str, queries, conn) -> dict:
    stage = next(stage for stage in quest["stages"] if stage["id"] == stage_id)
    if COMPANION_SHARE in stage.get("completion_conditions", {}).get("options", {}):
        player = await queries.get_player(player_id, conn=conn)
        (own,) = quests_for_player(player, [{**quest, "quest_id": quest_id, "stages": [stage]}])
        stage = own["stages"][0]
    return stage


async def _scene_transition(response: dict, quest: dict, original_stage: int, content) -> None:
    from scene_tools import detect_scene_transition

    response.pop("scene_transition", None)
    if not response["completed"] and quest.get("scene_graph"):
        scene_cache = await content.get_scenes_batch([e["scene_id"] for e in quest["scene_graph"]])
        transition = detect_scene_transition(scene_cache, quest, original_stage, response["new_stage"])
        if transition and transition["region_changed"]:
            response["scene_transition"] = {
                "from": transition["old_scene"]["name"],
                "to": transition["new_scene"]["name"],
                "region": transition["new_scene"]["region_type"],
            }


async def item_condition_satisfied(condition: dict, party_ids: Iterable[str], *, conn, queries=db_queries) -> bool:
    items = condition.get("items", [])
    if not items:
        raise ValueError("item_discovered requires at least one item")
    for pid in party_ids:
        player = await queries.get_player(pid, conn=conn)
        if player is None or not all(player.get("flags", {}).get(f"{item}.discovered") for item in items):
            continue
        held = [await queries.get_inventory_item(pid, item, conn=conn) for item in items]
        if all(row and row.get("quantity", 0) > 0 for row in held):
            return True
    return False


async def advance_quest_db(
    session: SessionData,
    quest_id: str,
    new_stage_id: int,
    option_id: str | None = None,
    *,
    conn,
    mutations=db_mutations,
    queries=db_queries,
    quest_queries=db_quest_queries,
    relationship_queries=db_relationship_queries,
    content=db_content_queries,
    milestones_mod=milestones,
    activities=db_activity_queries,
    divine_mutations=db_mutations_divine,
    scope: SkillScope | None = None,
    engine_start: bool = False,
) -> PendingQuest:
    deps = dict(
        mutations=mutations,
        queries=queries,
        quest_queries=quest_queries,
        relationship_queries=relationship_queries,
        content=content,
        milestones_mod=milestones_mod,
        activities=activities,
        divine_mutations=divine_mutations,
    )
    pending, quest = await _advance_one(
        session, quest_id, new_stage_id, option_id, conn=conn, scope=scope, engine_start=engine_start, **deps
    )
    while not pending.response["completed"]:
        index = pending.response["new_stage"]
        condition = quest["stages"][index].get("completion_conditions", {})
        if condition.get("type") != "item_discovered":
            break
        if not await item_condition_satisfied(condition, pending.party_ids, conn=conn, queries=queries):
            break
        following, quest = await _advance_one(
            session, quest_id, index + 1, None, conn=conn, scope=scope, engine_start=False, **deps
        )
        following.response["rewards_applied"] = (
            pending.response["rewards_applied"] + following.response["rewards_applied"]
        )
        beats = [p.response["narrative_beat"] for p in (pending, following) if p.response.get("narrative_beat")]
        if beats:
            following.response["narrative_beat"] = "\n".join(beats)
        openings = [
            line for step in (pending, following) for line in step.response.get("gate_openings", {}).get("lines", [])
        ]
        following.response.update(opening_cues(openings))
        if pending.xp:
            if following.xp is None:
                following.xp = pending.xp
            else:
                for name in ("xp_granted", "summary_xp_granted"):
                    setattr(following.xp, name, getattr(following.xp, name) + getattr(pending.xp, name))
                for pid, share in pending.xp.granted_by_player.items():
                    following.xp.granted_by_player[pid] = following.xp.granted_by_player.get(pid, 0) + share
                following.xp.attribute_increases = pending.xp.attribute_increases + following.xp.attribute_increases
                following.xp.elective_choices = pending.xp.elective_choices + following.xp.elective_choices
                following.xp.milestone_grants = pending.xp.milestone_grants + following.xp.milestone_grants
                following.xp.specialization_fork |= pending.xp.specialization_fork
                following.xp.leveled_up |= pending.xp.leveled_up
        following.response["attribute_increases"] = following.xp.attribute_increases if following.xp else []
        following.response["elective_choices"] = following.xp.elective_choices if following.xp else []
        following.response["milestone_grants"] = following.xp.milestone_grants if following.xp else []
        following.response["specialization_fork"] = following.xp.specialization_fork if following.xp else False
        (earlier,) = (p["members"] for t, p in pending.events if t == E.QUEST_UPDATED)
        for event_type, payload in following.events:
            if event_type == E.QUEST_UPDATED:
                payload["members"] = {**earlier, **payload["members"]}
        following.events = [(t, p) for t, p in pending.events if t != E.QUEST_UPDATED] + following.events
        following.notes = pending.notes + following.notes
        following.item_recipients = pending.item_recipients + following.item_recipients
        pending = following
    if pending.response["new_stage"] != new_stage_id:
        await _scene_transition(pending.response, quest, new_stage_id - 1, content)
    return pending
