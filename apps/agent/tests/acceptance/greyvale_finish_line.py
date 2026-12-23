"""Warm refresh and authored scene hints on the arc command session."""

import json
from collections import Counter
from typing import cast
from unittest.mock import AsyncMock, patch

from acceptance.greyvale_arc_walk_harness import QUEST, ArcWalk
from pack_files import pack_file

import db_content_queries
import db_session_queries
import event_types as E
from background_process import BackgroundProcess
from bg_speech import SpeechPriority
from combat_agent import CombatAgent
from companion_profiles import get_companion_profile
from event_bus import GameEvent
from exploration_agent import ExplorationAgent
from scene_tools import get_active_scene_for_context
from session_data import CompanionState

CONTENT = pack_file("quests.json")


def quest_corpus():
    quests = json.loads(CONTENT.read_text())
    assert quests and all(q["stages"] for q in quests)
    assert {s["completion_conditions"]["type"] for q in quests for s in q["stages"]} == {
        "location_reached",
        "knowledge_acquired",
        "combat_completed",
        "item_discovered",
        "npc_interaction",
        "decision_made",
    }
    return quests


class WarmArc(ArcWalk):
    bg: BackgroundProcess


async def start_warm(harness):
    # Entry owns voice and background startup; this harness owns its one background explicitly.
    harness.stack.enter_context(patch.object(ExplorationAgent, "_enter", new=AsyncMock()))
    arc = WarmArc()
    await arc.start(harness, "enter_mode", stage=None, agent=ExplorationAgent())
    arc.sd.companion = CompanionState(id="companion_kael", name="Kael")
    arc.bg = BackgroundProcess(arc.session, arc.sd)

    async def cleanup():
        if arc.sd.combat_state:
            await arc.pool.execute("DELETE FROM combat_instances WHERE combat_id=$1", arc.sd.combat_state.combat_id)
        await arc.pool.execute("DELETE FROM players WHERE player_id=$1", arc.player)

    harness.stack.callback(lambda: harness.run_sync(cleanup()))
    return arc


async def refresh(arc, quest, stage):
    await arc.pool.execute("DELETE FROM player_quests WHERE player_id=$1", arc.player)
    await arc.quest_row(quest, stage)
    await arc.bg._process_events([GameEvent(E.QUEST_UPDATED, {})], timed_out=False)
    return next(line for line in arc.session.current_agent.instructions.splitlines() if "  advance_quest:" in line)


async def scene_hint(arc, stage):
    await refresh(arc, QUEST, stage)
    quest = arc.bg._quest_cache[0]
    scene = get_active_scene_for_context(arc.bg._scene_cache, arc.bg._quest_cache, None)
    expected = next(e["scene_id"] for e in quest["scene_graph"] if stage in e["stage_refs"])
    assert scene is not None and scene["id"] == expected
    beat = scene["beats"][0]
    arc.sd.last_player_speech_time = arc.sd.last_agent_speech_end = 100
    arc.bg._speech_queue.clear()
    with patch("background_process.time.time", return_value=101 + beat["hint_delay_seconds"]):
        arc.bg._check_scene_beat_hints()
    (cue,) = arc.bg._speech_queue
    assert cue.priority == SpeechPriority.IMPORTANT
    assert beat["companion_hints"][0] in cue.instructions
    assert f"[{get_companion_profile(arc.sd.companion.id).voice_id}," in cue.instructions
    payload = await db_session_queries.get_session_init_payload(arc.player)
    (active,) = payload["quests"]
    assert active["hints"] == [hint for b in scene["beats"] for hint in b.get("companion_hints", [])]
    assert active["hints"]


def assert_finish(line, quest, index):
    stage = quest["stages"][index]
    cc = stage["completion_conditions"]
    kind = cc["type"]
    assert stage["objective"] in line
    fields = {
        "location_reached": [cc.get("location")],
        "knowledge_acquired": cc.get("required_info", []) + cc.get("sources", []),
        "combat_completed": [cc.get("encounter"), cc.get("outcome")],
        "item_discovered": [*cc.get("items", []), cc.get("location")],
        "npc_interaction": [cc.get("npc"), cc.get("topic")],
        "decision_made": [cc.get("decision"), *cc.get("options", [])],
    }[kind]
    assert fields and all(value and value in line for value in fields), line
    if kind == "decision_made":
        assert "ask the player aloud" in line
        for option, details in cc["options"].items():
            assert details["description"] in line
            assert f'update_quest(quest_id="{quest["id"]}", new_stage_id={index + 1}, option_id="{option}")' in line
    if kind not in {"location_reached", "combat_completed", "item_discovered", "decision_made"}:
        assert f'update_quest(quest_id="{quest["id"]}", new_stage_id={index + 1})' in line
    if kind == "knowledge_acquired":
        assert "once the player has learned" in line
    if kind in {"location_reached", "combat_completed", "item_discovered"}:
        assert "update_quest" not in line
    if kind == "location_reached":
        assert "arrival" in line
    if kind == "combat_completed":
        assert f'enter_mode(mode="combat", encounter_id="{cc["encounter"]}")' in line
        assert "when the fight begins" in line


async def enter_surfaced_combat(arc, line, stage=2, location="greyvale_wilderness_north"):
    encounter = line.split('encounter_id="', 1)[1].split('"', 1)[0]
    arc.sd.location_id = location
    await arc.pool.execute(
        "UPDATE players SET data=jsonb_set(data, '{location_id}', to_jsonb($2::text)) WHERE player_id=$1",
        arc.player,
        arc.sd.location_id,
    )
    assert await refresh(arc, QUEST, stage) == line
    arc.model.commands.append(("enter_mode", {"mode": "combat", "encounter_id": encounter}))
    with arc.sd._bind_authenticated_actor(arc.player, 1, lambda *_: None):
        await arc.session.run(user_input="The fight begins. Execute the command.")
    receipt = list(arc.model.receipts.values())[-1]
    assert receipt.name == "enter_mode" and not receipt.is_error, receipt.output
    assert isinstance(arc.session.current_agent, CombatAgent)
    state = arc.sd.combat_state
    assert state is not None and state.encounter_id == encounter
    saved = json.loads(await arc.pool.fetchval("SELECT data FROM combat_instances WHERE combat_id=$1", state.combat_id))
    assert saved["encounter_id"] == encounter
    template = await db_content_queries.get_encounter_template(encounter)
    assert template is not None
    assert Counter(p.creature_id for p in state.participants if p.type == "enemy") == Counter(
        enemy["creature_id"] for enemy in template["enemies"]
    )


async def assert_scheduled_quest_direction(harness, arc, set_clock):
    from acceptance.npc_schedule_harness import npc_schedule_override
    from acceptance.session_limits_harness import ManualClock
    from aethos_clock_fixture import dial_instant

    from guidance_session import GuidanceSession
    from session_limits import LimitClock

    study = "emris_study"
    dock = "accord_dockside"
    quest = next(row for row in quest_corpus() if row["id"] == QUEST)
    index = next(i for i, stage in enumerate(quest["stages"]) if stage["id"] == "stage_5_return")
    await arc.quest_row(QUEST, index)

    async def check(hour, minute, target, first, hint):
        set_clock(dial_instant(hour, day=2, minute=minute))
        clock = ManualClock()
        arc.bg._guidance = GuidanceSession(arc.session, arc.sd, cast(LimitClock, clock))
        await arc.bg.refresh_companion_context()
        line = next(line for line in arc.session.current_agent.instructions.splitlines() if "advance_quest:" in line)
        assert arc.bg._guidance._objectives[0].quest_id == first
        clause = next(clause for clause in line.split("; ") if "scholar_emris" in clause)
        assert f"scholar_emris at {target}" in clause
        assert_finish(clause, quest, index)
        deadline = arc.bg._guidance._deadline()
        assert deadline is not None
        await clock.advance_to(deadline)
        request = arc.bg._guidance.request()
        assert request is not None and hint in request[1]

    main_hint = quest["global_hints"]["stage_5_return"][0]
    competing_hint = "Look near the tide line."
    for room in (dock, study):
        arc.sd.location_id = room
        await arc.pool.execute(
            "UPDATE players SET data=jsonb_set(data, '{location_id}', to_jsonb($2::text)) WHERE player_id=$1",
            arc.player,
            room,
        )
        competitor = await arc.private_quest(harness, {"type": "location_reached", "location": room}, room)
        await arc.pool.execute(
            "UPDATE quests SET data=data || $2::jsonb WHERE id=$1",
            competitor,
            json.dumps({"global_hints": {"reach": [competing_hint]}}),
        )
        for hour, minute, target in ((10, 0, dock), (23, 30, study)):
            first, hint = (QUEST, main_hint) if room == target else (competitor, competing_hint)
            await check(hour, minute, target, first, hint)
        if room == study:
            async with npc_schedule_override("scholar_emris", {"23:00-08:00": study}):
                await check(10, 0, study, QUEST, main_hint)
        await arc.pool.execute("DELETE FROM player_quests WHERE quest_id=$1", competitor)
