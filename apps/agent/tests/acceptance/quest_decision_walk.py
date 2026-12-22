"""Registered decision commands and committed database snapshots."""

import json
from typing import cast

from acceptance.greyvale_finish_line import WarmArc, assert_finish, refresh, start_warm
from livekit.agents import AgentSession

import db_content_queries
import db_mutations
import db_queries
import db_quest_queries
import db_relationship_queries
import event_types as E
from background_process import BackgroundProcess
from exploration_agent import ExplorationAgent
from session_data import SessionData

ARTIFACT_KNOWLEDGE = {
    "keep_artifact": "The companion does not know about the artifact; do not disclose it through companion speech.",
    "show_companion": "The companion knows about the artifact.",
}


class DecisionWalk(WarmArc):
    quest: str
    stage: int
    line: str


async def decision_walk(harness, quest="greyvale_anomaly", stage=6):
    arc = cast(DecisionWalk, await start_warm(harness))
    arc.quest = quest
    arc.stage = stage
    await arc.pool.execute("UPDATE players SET data=data || '{\"xp\":100}'::jsonb WHERE player_id=$1", arc.player)
    assert arc.sd.companion is not None
    await db_mutations.set_npc_disposition(arc.sd.companion.id, arc.player, "hostile", "setup")
    await db_mutations.add_inventory_item(arc.player, "veythar_sealed_artifact", 1, tainted=False)
    line = await refresh(arc, quest, stage)
    authored = await db_content_queries.get_quest(quest)
    assert authored is not None
    assert_finish(line, authored, stage)
    arc.line = line
    return arc


async def command(arc, destination, option=None, *, actor=None):
    args = {"quest_id": arc.quest, "new_stage_id": destination}
    if option is not None:
        args["option_id"] = option
    arc.model.commands.append(("update_quest", args))
    with arc.sd._bind_authenticated_actor(actor or arc.player, 1, lambda *_: None):
        await arc.session.run(user_input="Execute the chosen quest command.")
    receipt = list(arc.model.receipts.values())[-1]
    assert receipt.name == "update_quest"
    return receipt


async def snapshot(arc, player=None):
    pid = player or arc.player
    return (
        await arc.pool.fetchval("SELECT data::text FROM players WHERE player_id=$1", pid),
        await arc.pool.fetchval(
            "SELECT data::text FROM player_quests WHERE player_id=$1 AND quest_id=$2", pid, arc.quest
        ),
        await db_relationship_queries.get_npc_disposition(arc.sd.companion.id, pid),
        [
            tuple(r)
            for r in await arc.pool.fetch("SELECT * FROM player_inventory WHERE player_id=$1 ORDER BY item_id", pid)
        ],
    )


async def assert_choice(arc, option):
    before = await snapshot(arc)
    decision = "artifact_choice" if arc.quest == "greyvale_anomaly" else "fortification_choice"
    if decision == "artifact_choice":
        assert f'option_id="{option}"' in arc.line
    receipt = await command(arc, arc.stage + 1, option)
    assert not receipt.is_error, receipt.output
    player = await db_queries.get_player(arc.player)
    row = await db_quest_queries.get_player_quest(arc.player, arc.quest)
    assert player is not None and row is not None
    assert len(row["completed_stages"]) == arc.stage + 1
    assert row["decisions"] == {decision: option}
    flags = player["flags"]
    if decision == "artifact_choice":
        show = option == "show_companion"
        assert flags.get("companion_knows_artifact") is (True if show else None)
        assert flags.get("player_has_veythar_artifact") is (None if show else True)
        assert await db_relationship_queries.get_npc_disposition(arc.sd.companion.id, arc.player) == (
            "friendly" if show else "hostile"
        )
        assert player["xp"] == 100
        assert row.get("status", "active") == "active"
    else:
        assert flags["millhaven_fortification"] == option
        expected = {"north_barricade": (3, 0, 0), "watchtower": (0, 3, 0), "evacuation_supplies": (0, 0, 3)}[option]
        assert tuple(flags[f"millhaven_{key}"] for key in ("defense", "warning", "evacuation")) == expected
        assert row["status"] == "completed" and player["xp"] == json.loads(before[0])["xp"] + 100
    after = await snapshot(arc)
    assert after != before
    count = len(arc.events)
    for replay in (option, "keep_artifact" if option == "show_companion" else "show_companion"):
        assert (await command(arc, arc.stage + 1, replay)).is_error
        assert await snapshot(arc) == after and len(arc.events) == count
    if decision == "artifact_choice":
        await assert_remembered(arc, option)
        receipt = await command(arc, 8)
        assert not receipt.is_error, receipt.output
        row = await db_quest_queries.get_player_quest(arc.player, arc.quest)
        assert row is not None
        assert row["decisions"] == {decision: option} and row["status"] == "completed"
        player = await db_queries.get_player(arc.player)
        assert player is not None and player["xp"] == 300
        await assert_remembered(arc, option)


async def assert_remembered(arc, option, knowledge=None):
    events = arc.sd.event_bus.drain()
    assert any(e.event_type == E.QUEST_UPDATED and e.payload["quest_id"] == arc.quest for e in events)
    await arc.bg._process_events(events, timed_out=False)
    assert_decision_instructions(arc.session.current_agent.instructions, option, knowledge)


def assert_decision_instructions(instructions, option, knowledge=None):
    expected = ARTIFACT_KNOWLEDGE[option] if knowledge is None else knowledge
    assert f"REMEMBERED DECISION — greyvale_anomaly.artifact_choice = {option}. {expected}" in instructions
    for choice, sentence in ARTIFACT_KNOWLEDGE.items():
        if choice != option or knowledge is not None:
            assert sentence not in instructions, (option, sentence)
    assert "That tablet is still humming" not in instructions


async def assert_completed_decision_on_resume(arc, option, knowledge=None):
    assert not any(quest["id"] == arc.quest for quest in await db_quest_queries.get_active_player_quests(arc.player))
    sd = SessionData(player_id=arc.player, location_id=arc.sd.location_id, room=arc.sd.room)
    async with AgentSession(llm=arc.model, userdata=sd) as session:
        await session.start(ExplorationAgent())
        await BackgroundProcess(session, sd).refresh_companion_context()
        assert_decision_instructions(session.current_agent.instructions, option, knowledge)
