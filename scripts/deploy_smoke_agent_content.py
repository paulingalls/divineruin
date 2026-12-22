"""Product receipts for the seeded content loaded by the agent and worker."""

import asyncio
import importlib
import json
import sys
from datetime import datetime, timedelta
from fractions import Fraction
from types import SimpleNamespace

import db
import event_types as E
from action_sound_content import ACTION_SOUND_EXPORTS, publish_action_sound
from aethos_clock import (
    GameTime,
    aethos_dawn,
    aethos_day,
    aethos_instant,
    game_time,
    period,
    world_clock,
)
from check_payloads import SkillCheck
from combat_sound_content import COMBAT_SOUND_EXPORTS
from combat_sound_events import publish_combat_sounds
from conditions import get_condition_effects
from creation_agent import CreationAgent
from creation_tools import push_creation_cards, set_creation_choice
from creature_combat_loader import load_creature_enemy
from god_whisper_data import get_god_profile
from npcs import all_npcs
from patron_deeds import judge_pending_deeds
from production_preflight import production_preflight
from session_data import CreationState, SessionData
from traveling_merchant import is_present, opening, parse_itinerary


async def probe(command: str, expected: dict) -> None:
    importlib.import_module("agent" if command == "agent" else "async_worker")
    await production_preflight(command)
    try:
        assert expected["prompt_title"] in CreationAgent().instructions
        session = SessionData("smoke-content", "accord_guild_hall", creation_state=CreationState())
        context = SimpleNamespace(userdata=session)
        for category in ("race", "class", "deity"):
            cards = json.loads(await push_creation_cards(context, category))
            assert [option["id"] for option in cards["options"]] == expected["creation_offers"][category]
            if category == "deity" and "kaelen" in expected["creation_offers"][category]:
                chosen = next(option for option in cards["options"] if option["id"] == "kaelen")
                assert chosen["name"] == expected["kaelen"]
        choice = json.loads(await set_creation_choice(context, "deity", "kaelen"))
        assert choice["value"] == "kaelen"
        assert get_god_profile("kaelen").displeasure_prompt == expected["displeasure"]
        assert get_condition_effects([{"type": "iron_resolve"}]).check_modifier == expected["iron_resolve"]

        schema = SkillCheck.model_json_schema()["properties"]["synergy_context"]
        assert schema["type"] == "string" and schema["enum"] == expected["tags"]
        for tag in expected["tags"]:
            assert (
                SkillCheck(
                    kind="skill",
                    synergy_context=tag,
                    skill="insight",
                    difficulty="easy",
                    context_description="Listen for an omen",
                    hearing_only=False,
                ).synergy_context
                == tag
            )

        dawn = datetime.fromisoformat(expected["first_dawn"])
        assert aethos_dawn(1) == dawn
        assert aethos_day(dawn - timedelta(microseconds=1)) == 0
        assert aethos_day(dawn) == 1
        assert aethos_dawn(2) - dawn == timedelta(hours=48)
        assert period(dawn) == "dawn"
        night_hour = dict(world_clock().periods)["night"]
        night_offset = Fraction((night_hour - world_clock().day_start_hour) * 3_600_000)
        assert period(aethos_instant(GameTime(1, night_offset))) == "night"
        instant = dawn - timedelta(milliseconds=1)
        assert aethos_instant(game_time(instant)) == instant
        traveler = next(npc for npc in all_npcs() if "itinerary" in npc)
        itinerary = parse_itinerary(traveler["id"], traveler)
        slot = opening(traveler["id"], itinerary, dawn)
        assert not is_present(itinerary, slot, itinerary.location_id, slot.opens_at - timedelta(seconds=1))
        assert is_present(itinerary, slot, itinerary.location_id, slot.opens_at)
        assert aethos_day(slot.opens_at) == slot.today
        dawn_minute = world_clock().day_start_hour * 60
        assert game_time(slot.opens_at).milliseconds_since_dawn == (itinerary.opens_minute - dawn_minute) * 60_000
        assert game_time(slot.closes_at).milliseconds_since_dawn == (itinerary.closes_minute - dawn_minute) * 60_000
        assert slot.closes_at - slot.opens_at == timedelta(hours=28)

        await publish_action_sound(session, ACTION_SOUND_EXPORTS["ACTION_TRAVEL"])
        await publish_combat_sounds(session, [COMBAT_SOUND_EXPORTS["SOUND_COMBAT_START"]])
        assert [event.payload for event in session.event_bus.drain() if event.event_type == E.PLAY_SOUND] == [
            {"sound_name": expected["action_sound"]},
            {"sound_name": expected["combat_sound"]},
        ]

        enemy = await load_creature_enemy("bandit_captain", encounter_id="smoke", enemy_id="captain", role="standard")
        assert enemy["creature_id"] == "bandit_captain"

        async with db.transaction() as conn:
            await conn.execute(
                "INSERT INTO players (player_id, data) VALUES ($1, $2)",
                session.player_id,
                json.dumps(
                    {
                        "divine_favor": {"patron": "none", "level": 0, "max": 100},
                        "patron_deeds": {"won_alone": "pending"},
                        "unbound_autonomy": {
                            "level": 38,
                            "max": 100,
                            "tier": "Self-Reliant",
                        },
                    }
                ),
            )
            grant = await judge_pending_deeds(session.player_id, conn=conn, pending_events=[])
            assert grant.reached_tier == expected["autonomy"]["tier"]
            state = json.loads(await conn.fetchval("SELECT data FROM players WHERE player_id = $1", session.player_id))
            assert state["unbound_autonomy"] == expected["autonomy"]
            assert state["patron_deeds"] == {}
            await conn.execute("DELETE FROM players WHERE player_id = $1", session.player_id)
        print(
            f"{command} content receipts for {expected['prompt_title']}: {expected['kaelen']}, {dawn.isoformat()}, {state['unbound_autonomy']}"
        )
    finally:
        await db.close_all()


if __name__ == "__main__":
    asyncio.run(probe(sys.argv[1], json.loads(sys.argv[2])))
