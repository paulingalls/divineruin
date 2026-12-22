"""Room-level observations for the rider, hints and first combat handoff."""

import json
import time

from acceptance.first_episode_harness import until

import aethos_clock
import db_content_queries
import db_queries
import db_quest_queries
import event_types as E
from bg_speech import SpeechPriority
from event_bus import GameEvent


def requested(run, text):
    return any(
        text in (item.text_content or "")
        for request in run.requests
        for item in request["chat_ctx"].items
        if hasattr(item, "text_content")
    )


async def silence(run, hint):
    sd = run.session.userdata
    sd.last_player_speech_time = sd.last_agent_speech_end = time.time() - 120
    sd.background._scene_hint_state["last_hint_time"] = 0
    period = aethos_clock.period(aethos_clock.now())
    sd.event_bus.publish(
        GameEvent(event_type=E.LOCATION_CHANGED, payload={"location_id": sd.location_id, "time_of_day": period})
    )
    await until(lambda: requested(run, hint))


async def item_packets(run, offsets, item_id):
    acquired_offset, inventory_offset = offsets
    await until(
        lambda: (
            any(p["item_id"] == item_id for p in run.packets(E.ITEM_ACQUIRED)[acquired_offset:])
            and any(
                any(item["id"] == item_id for item in p["inventory"])
                for p in run.packets(E.INVENTORY_UPDATED)[inventory_offset:]
            )
        )
    )
    acquired = next(p for p in run.packets(E.ITEM_ACQUIRED)[acquired_offset:] if p["item_id"] == item_id)
    snapshot = next(
        p
        for p in run.packets(E.INVENTORY_UPDATED)[inventory_offset:]
        if any(item["id"] == item_id for item in p["inventory"])
    )
    assert acquired["player_id"] == snapshot["player_id"] == run.player_id
    assert isinstance(snapshot["inventory"], list)
    return acquired, next(item for item in snapshot["inventory"] if item["id"] == item_id)


async def finish_first_episode(run):
    sd = run.session.userdata
    scene = await db_content_queries.get_scene("scene_rider_arrival")
    assert scene is not None
    instructions = scene["instructions"]
    await until(lambda: any(text == instructions for _, text in run.speeches))
    assert [(priority, text) for priority, text in run.speeches if text == instructions] == [
        (SpeechPriority.CRITICAL, instructions)
    ]
    await until(lambda: requested(run, instructions))
    assert await db_quest_queries.get_player_flag_value(run.player_id, "first_episode") == "rider"
    await silence(run, scene["beats"][0]["companion_hints"][0])
    for destination in ("accord_guild_hall", "accord_guild_infirmary", "accord_guild_hall", "accord_guild_infirmary"):
        result = await run.turn("move_player", destination_id=destination)
        assert not result.is_error, result.output
        saved = await db_queries.get_player(run.player_id)
        assert saved is not None and saved["location_id"] == destination
    await silence(run, scene["beats"][0]["companion_hints"][1])
    assert run.session.current_agent.__class__.__name__ == "ExplorationAgent"
    offsets = len(run.packets(E.ITEM_ACQUIRED)), len(run.packets(E.INVENTORY_UPDATED))
    receipt = await run.turn("transact", item_id="shortsword_basic", delta=1, action="exchange", source="looted")
    assert not receipt.is_error, receipt.output
    acquired, shortsword = await item_packets(run, offsets, "shortsword_basic")
    assert acquired["name"] == "Shortsword"
    assert acquired["image_url"] == shortsword["image_url"] == "/api/assets/images/item_shortsword"

    receipt = await run.turn("enter_mode", mode="combat", encounter_id="fragment_shadeling")
    assert not receipt.is_error, receipt.output
    await until(lambda: run.session.current_agent.__class__.__name__ == "CombatAgent")
    cs = sd.combat_state
    assert cs is not None
    assert cs.location_id == "accord_guild_infirmary"
    enemies = [p for p in cs.participants if p.type == "enemy"]
    assert len(enemies) == 1 and enemies[0].role == "standard"
    enemies[0].hp_current = 0
    enemies[0].is_fallen = True
    snapshot_count = len(run.packets(E.SESSION_INIT))
    offsets = len(run.packets(E.ITEM_ACQUIRED)), len(run.packets(E.INVENTORY_UPDATED))
    receipt = await run.turn("end_combat", outcome="victory")
    assert not receipt.is_error, receipt.output
    aftermath = scene["aftermath"]
    result = json.loads(receipt.output)
    settled = result["scene_encounters"]["first_episode"]
    assert settled["first_episode"] == "complete"
    assert settled["item_id"] == "greyvale_veil_fragment"
    assert (settled["quest"]["quest_id"], settled["quest"]["new_stage"]) == ("greyvale_anomaly", 0)
    assert settled["aftermath"] == aftermath
    assert "first_episode" not in result
    # LiveKit sets current_agent before the new activity can receive the next turn.
    await until(lambda: len(run.packets(E.SESSION_INIT)) > snapshot_count)
    assert run.session.current_agent.__class__.__name__ == "ExplorationAgent"
    run.requests.clear()
    receipt = await run.turn("query_info", kind="inventory")
    assert not receipt.is_error, receipt.output
    assert requested(run, aftermath)
    player = await db_queries.get_player(run.player_id)
    assert player is not None
    assert player["flags"]["first_episode"] == "complete"
    quest = await db_quest_queries.get_player_quest(run.player_id, "greyvale_anomaly")
    assert quest is not None
    assert (quest.get("status", "active"), quest["stage_id"]) == ("active", "stage_1_investigate")
    assert player["xp"] < 75 and sd.session_xp_earned < 75 and player["level"] == 1
    inventory = await db_queries.get_player_inventory(run.player_id)
    fragments = [r for r in inventory if r["id"] == "greyvale_veil_fragment"]
    assert len(fragments) == 1 and fragments[0]["slot_info"]["quantity"] == 1
    await until(lambda: run.packets(E.QUEST_UPDATED))
    acquired, fragment = await item_packets(run, offsets, "greyvale_veil_fragment")
    assert "image_url" not in acquired
    assert "image_url" not in fragment
    assert sum(text == instructions for _, text in run.speeches) == 1
    await until(
        lambda: (
            (context := sd.background._scene_contexts.get("first_episode")) is not None and context.state == "complete"
        )
    )
    assert sd.background._task is not None and not sd.background._task.done()
    print(f"first episode total XP={player['xp']}; session XP={sd.session_xp_earned}")
