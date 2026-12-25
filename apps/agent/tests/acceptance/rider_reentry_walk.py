"""Persisted re-entry, reconnect and terminal defeat in a real room."""

import asyncio
from datetime import UTC, datetime
from unittest.mock import patch

from acceptance._capstone_helpers import _d20
from acceptance.first_episode_harness import episode, store_opening_progress, until
from acceptance.first_episode_settlement_harness import rider_state, save_rider_state
from acceptance.rider_walk import requested, silence
from livekit.agents import llm
from quest_fixtures import stored_quest_progress

import db
import db_content_queries
import db_mutations
import db_mutations_companion
import db_mutations_death
import db_queries
import db_quest_queries
import event_types as E
from creation_rules import build_character_data
from exploration_agent import ExplorationAgent


async def saved_rider(player_id, *, closed=False):
    row = build_character_data("Vale", "human", "warrior", "kaelen", "", created_at=datetime.now(UTC))
    row.update(
        location_id="accord_market_square",
        flags={"companion_met": True},
    )
    await db_mutations.create_player(player_id, None, row)
    await store_opening_progress(player_id, closed=True)
    await save_rider_state(player_id, closed=closed)
    await db_mutations_companion.upsert_companion_relationship(
        player_id, "companion_lira", relationship_tier=1, session_count=1, affinity=0, session_memories=[]
    )


async def reenter(run):
    sd = run.session.userdata
    await until(lambda: run.session.current_speech is None and not sd.background._speech_queue)
    agent = ExplorationAgent(initial_location=sd.location_id)
    run.session.update_agent(agent)
    await until(lambda: run.session.current_agent is agent)
    await asyncio.sleep(0.1)


async def reentry_and_defeat(server, tmp_path):
    async with episode(server, tmp_path, prepare=saved_rider, initial_agent="ExplorationAgent", preserve=True) as run:
        pid = run.player_id
        await run.reconnect()
        await reenter(run)
        assert not any("fragment_shade" in text for _, text in run.speeches)
    async with episode(server, tmp_path, player_id=pid, initial_agent="ExplorationAgent") as run:
        sd = run.session.userdata
        assert (await rider_state(pid)).outcome == "begun"
        scene = await db_content_queries.get_scene("scene_rider_arrival")
        assert scene is not None
        instructions = scene["instructions"]
        receipt = await run.turn("query_info", kind="location", target_id=sd.location_id)
        assert not receipt.is_error, receipt.output
        assert requested(run, instructions)
        for destination in ("accord_guild_hall", "accord_market_square"):
            receipt = await run.turn("move_player", destination_id=destination)
            assert not receipt.is_error, receipt.output
        pool = await db.get_pool()
        for receipt, onboarding, active_quest in (
            ("complete", "complete", False),
            (None, "complete", True),
            (None, 2, False),
            (None, None, False),
        ):
            await pool.execute("DELETE FROM public.scene_state WHERE player_id=$1", pid)
            if receipt is not None:
                await save_rider_state(pid, closed=True)
            if onboarding is not None:
                await store_opening_progress(pid, closed=onboarding == "complete")
            if active_quest:
                await db_mutations.set_player_quest(
                    pid, "greyvale_anomaly", await stored_quest_progress("greyvale_anomaly", 0, status="active")
                )
            else:
                await pool.execute("DELETE FROM player_quests WHERE player_id=$1", pid)
            await reenter(run)
            state = await rider_state(pid)
            assert state.closed if receipt else state.outcome is None
            for destination in ("accord_guild_hall", "accord_market_square"):
                movement = await run.turn("move_player", destination_id=destination)
                assert not movement.is_error and instructions not in movement.output
            assert (await rider_state(pid)) == state
        assert not any("fragment_shade" in text for _, text in run.speeches)
        await store_opening_progress(pid, closed=True)
        for destination in ("accord_guild_hall", "accord_market_square"):
            movement = await run.turn("move_player", destination_id=destination)
            assert not movement.is_error
        assert "Hooves stumble over the square cobbles" in movement.output
        assert (await rider_state(pid)).outcome == "begun"
        await reenter(run)
        assert not any("Hooves stumble over the square cobbles" in text for _, text in run.speeches)
        await silence(run, scene["beats"][0]["companion_hints"][0])
        for destination in ("accord_guild_hall", "accord_guild_infirmary"):
            result = await run.turn("move_player", destination_id=destination)
            assert not result.is_error, result.output
        run.requests.clear()
        receipt = await run.turn("query_info", kind="location", target_id=sd.location_id)
        assert not receipt.is_error, receipt.output
        assert requested(run, instructions)
        receipt = await run.turn("enter_mode", mode="combat", encounter_id="fragment_shade")
        assert not receipt.is_error, receipt.output
        await until(lambda: run.session.current_agent.__class__.__name__ == "CombatAgent")
        cs = sd.combat_state
        assert cs is not None
        for actor in cs.participants:
            if actor.type != "enemy":
                actor.hp_current = 0
                actor.is_fallen = True
        player_actor = cs.get_participant(pid)
        assert player_actor is not None
        player_actor.death_save_failures = 2
        with patch("combat_resolution.dice_roll", return_value=_d20(1)):
            receipt = await run.turn("request_death_save", player_id=pid)
        assert not receipt.is_error, receipt.output
        enemy = next(p for p in cs.participants if p.type == "enemy")
        receipt = await run.turn(
            "declare_phase", declarations=[{"reshape": [], "kind": "defend", "actor_id": enemy.id}]
        )
        assert not receipt.is_error, receipt.output
        snapshot_count = len(run.packets(E.SESSION_INIT))
        for _ in range(8):
            receipt = await run.turn("resolve_phase")
            assert not receipt.is_error, receipt.output
            if sd.combat_state is None:
                break
        assert sd.combat_state is None
        # LiveKit sets current_agent before the new activity can receive the next turn.
        await until(lambda: len(run.packets(E.SESSION_INIT)) > snapshot_count)
        assert run.session.current_agent.__class__.__name__ == "ExplorationAgent"
        saved = await db_queries.get_player(pid)
        assert saved is not None
        assert saved["hp"]["current"] > 0 and saved["location_id"] == sd.location_id
        assert (await db_mutations_death.read_death_history(pid))["count"] == 1
        assert (await rider_state(pid)).closed
        quest = await db_quest_queries.get_player_quest(pid, "greyvale_anomaly")
        assert quest is not None
        assert quest["stage_id"] == "stage_1_investigate"
        fragments = [i for i in await db_queries.get_player_inventory(pid) if i["id"] == "greyvale_veil_fragment"]
        assert len(fragments) == 1 and fragments[0]["slot_info"]["quantity"] == 1
        background = sd.background
        assert background is not None
        await until(lambda: "scene_rider_arrival" not in background._open_scene_ids)
        assert background._task is not None and not background._task.done()
        summary = " ".join(
            item.text_content or ""
            for item in run.session.current_agent.chat_ctx.items
            if isinstance(item, llm.ChatMessage)
        )
        assert "Combat resolved: defeat." in summary
        assert scene["aftermath"] in summary
        run.requests.clear()
        receipt = await run.turn("query_info", kind="inventory")
        assert not receipt.is_error, receipt.output
        assert requested(run, scene["aftermath"])
