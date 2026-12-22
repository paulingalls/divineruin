"""Capture real reward room bytes and check them against committed player state."""

import asyncio
import json
from decimal import Decimal
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock, MagicMock

from _paid_tests import install_paid_call_guard
from acceptance.loot_harness import LootHarness
from acceptance.merchant_harness import EBB, EXCHANGE, fund_merchant, merchant_session, stock
from aethos_clock_fixture import fixed_clock
from catalog_fixtures import install_session_catalogs, install_test_catalogs
from livekit.agents import Agent, AgentSession
from quest_fixtures import stored_quest_progress
from sample_fixtures import make_mock_room

import db
import db_content_queries
import db_mutations
import db_queries
import event_types as E
from alignment_heartbeat import AlignmentHeartbeat
from check_tools import check
from dice import scripted_rolls
from game_events import publish_game_event
from participant_lifecycle import _setup_party_join
from quest_tools import update_quest
from session_startup import GameplayInputOwner
from tool_support import build_item_acquired_payload

QUEST = "fixture_lamp_rounds"
SWORD = "longsword_guild"
REWARDS = {
    E.XP_AWARDED,
    E.LEVEL_UP,
    E.SKILL_TIER_ADVANCED,
    E.DIVINE_FAVOR_CHANGED,
    E.SPECIALIZATION_CHOICE,
    E.ITEM_ACQUIRED,
    E.ITEM_DURABILITY_HIT,
    E.CURRENCY_GAINED,
    E.CURRENCY_SPENT,
    E.QUEST_UPDATED,
}


def room_rewards(room) -> list[str]:
    send = room.local_participant.publish_data
    assert isinstance(send, AsyncMock)
    packets = []
    for call in send.await_args_list:
        raw = call.args[0].decode()
        if json.loads(raw)["type"] in REWARDS:
            assert call.kwargs == {"reliable": True, "topic": "game_events"}, call.kwargs
            packets.append(raw)
    return packets


def addressed(packets: list[str], event: str, player_id: str) -> list[dict]:
    return [
        packet
        for raw in packets
        if (packet := json.loads(raw))["type"] == event and packet.get("player_id") == player_id
    ]


async def win(walk: LootHarness) -> None:
    for _ in range(12):
        await walk.command(
            "declare_phase",
            {
                "declarations": [
                    {
                        "kind": "attack",
                        "actor_id": walk.players[0],
                        "action": "Longsword",
                        "target_id": walk.enemies[0],
                        "held_item_id": "",
                        "quick_fingers_mode": "",
                        "quick_fingers_item": "",
                        "rider": "",
                        "reshape": [],
                    },
                    {"kind": "defend", "actor_id": walk.players[1], "reshape": []},
                    {"kind": "defend", "actor_id": walk.enemies[0], "reshape": []},
                ],
            },
        )
        with scripted_rolls({20: 20, 8: 8, 6: 6, 4: 4}):
            await walk.drain()
        if walk.sd.combat_state is None:
            return
    raise AssertionError("The registered attacks never won the encounter")


async def victory_and_quest() -> dict:
    walk = LootHarness()
    lifecycle = None
    try:
        seed = {
            "level": 4,
            "xp": 900,
            "deity": "kaelen",
            "divine_favor": {"patron": "kaelen", "level": 10, "max": 100, "last_whisper_level": 10},
        }
        with scripted_rolls({20: 14}):
            await walk.start_loot("bandit_captain", ({}, {}), 1, player_overrides=seed)
        hero, guest = walk.players
        room = walk.sd.room
        assert room is not None
        await walk.pool.execute(
            "UPDATE players SET data = data || $2::jsonb WHERE player_id=$1", guest, json.dumps(seed)
        )
        cast(MagicMock, room).remote_participants = {pid: SimpleNamespace(identity=pid) for pid in walk.players}
        lifecycle = _setup_party_join(room, walk.sd)
        walk.sd.multiplayer_owner = GameplayInputOwner(lifecycle, MagicMock(), MagicMock())
        for pid in walk.players:
            assert await lifecycle.authorize(pid) is not None
        await stock(hero, SWORD, 1, equipped=True)
        await win(walk)
        assert walk.last_result["outcome"] == "victory", walk.last_result
        clock = iter((0.0, 1201.0))
        await AlignmentHeartbeat(walk.sd, now=lambda: next(clock)).maybe_tick()
        victory = room_rewards(room)
        for pid in walk.players:
            player = await db_queries.get_player(pid)
            assert player is not None
            (xp,) = addressed(victory, E.XP_AWARDED, pid)
            (coin,) = addressed(victory, E.CURRENCY_GAINED, pid)
            (favor,) = addressed(victory, E.DIVINE_FAVOR_CHANGED, pid)
            items = addressed(victory, E.ITEM_ACQUIRED, pid)
            assert xp["new_xp"] == player["xp"] == 1012 and xp["new_level"] == player["level"] == 4
            assert coin["new_balance"] == player["gold"] > 0
            assert favor["new_level"] == player["divine_favor"]["level"] == 12
            inventory = await db_queries.get_player_inventory(pid)
            assert items and {item["item_id"] for item in items} <= {item["id"] for item in inventory}
            for item in items:
                definition = await db_content_queries.get_item(item["item_id"])
                if definition is None:
                    definition = await db_content_queries.get_material_definition(item["item_id"])
                assert definition is not None and all(
                    item[key] == definition[key] for key in ("name", "description", "rarity")
                )
                assert item["quantity"] == next(
                    row["slot_info"]["quantity"] for row in inventory if row["id"] == item["item_id"]
                )
        (durability,) = [json.loads(raw) for raw in victory if json.loads(raw)["type"] == E.ITEM_DURABILITY_HIT]
        assert durability["item_id"] == SWORD
        equipped = await db_queries.get_inventory_item(hero, SWORD)
        assert equipped is not None and equipped["current_hits"] == durability["current_hits"]
        before = len(victory)

        # The post-combat commands use the same session data and the registered tools.
        await walk.session.aclose()
        walk.session = AgentSession(llm=walk.model, max_tool_steps=5, userdata=walk.sd)
        await walk.session.start(Agent(instructions="Execute the command.", tools=[check, update_quest]))
        await walk.pool.execute(
            "INSERT INTO skill_advancement (player_id, skill_id, tier, use_counter) VALUES ($1,$2,$3,$4)",
            hero,
            "perception",
            "untrained",
            7,
        )
        with scripted_rolls({20: 14}):
            skill = await walk.command(
                "check",
                {
                    "roll": {
                        "kind": "skill",
                        "skill": "perception",
                        "difficulty": "easy",
                        "context_description": "Listen for approaching steps",
                        "hearing_only": False,
                        "synergy_context": "none",
                    }
                },
            )
        assert skill["advancement"]["narrative_cue"], skill
        (tier,) = [
            json.loads(raw) for raw in room_rewards(room)[before:] if json.loads(raw)["type"] == E.SKILL_TIER_ADVANCED
        ]
        assert tier["skill"] == skill["skill"] == "perception"
        assert tier["old_tier"] == skill["advancement"]["old_tier"] == "untrained"
        assert tier["new_tier"] == skill["advancement"]["new_tier"] == "trained"

        await db_mutations.set_player_quest(
            hero, QUEST, await stored_quest_progress(QUEST, 6, quest_name="The Lamp Rounds")
        )
        await db_mutations.set_player_quest(guest, QUEST, await stored_quest_progress(QUEST, 0))
        active = await walk.command("update_quest", {"quest_id": QUEST, "new_stage_id": 7})
        done = await walk.command("update_quest", {"quest_id": QUEST, "new_stage_id": 8})
        quest = room_rewards(room)[before:]
        steps = [packet for raw in quest if (packet := json.loads(raw))["type"] == E.QUEST_UPDATED]
        assert [p["new_stage"] for p in steps] == [active["new_stage"], done["new_stage"]] == [7, 8]
        assert [p["objective"] for p in steps] == [active["objective"], done["objective"]]
        assert done["completed"]
        for pid in walk.players:
            player = await db_queries.get_player(pid)
            assert player is not None
            (xp,) = addressed(quest, E.XP_AWARDED, pid)
            (favor,) = addressed(quest, E.DIVINE_FAVOR_CHANGED, pid)
            (level,) = addressed(quest, E.LEVEL_UP, pid)
            (choice,) = addressed(quest, E.SPECIALIZATION_CHOICE, pid)
            assert xp["new_xp"] == player["xp"] == 1162 and xp["new_level"] == player["level"] == level["to_level"] == 5
            assert favor["new_level"] == player["divine_favor"]["level"] == 17
            assert choice["options"] and not player.get("specialization")
        return {"hero": hero, "guest": guest, "victory": victory, "quest": quest}
    finally:
        if lifecycle is not None:
            await lifecycle.aclose()
        await walk.close()


async def purchase() -> str:
    async with merchant_session(location=EXCHANGE, npc=EBB, held=0, gold=7) as trade:
        room = trade.data.room
        assert room is not None
        await fund_merchant(EBB, 600, current_inventory={"spear_common": 2})
        quote = await trade.purchase("spear_common", EBB, 1)
        offer = json.loads(quote.output)
        assert not quote.is_error and offer["status"] == "offer" and not room_rewards(room), offer
        buy = await trade.purchase("spear_common", EBB, 1, offer["offer_id"])
        receipt = json.loads(buy.output)
        assert not buy.is_error and receipt["status"] == "purchased", receipt
        (packet,) = room_rewards(room)
        spend = json.loads(packet)
        player = await db_queries.get_player(trade.player_id)
        assert player is not None
        assert spend["type"] == E.CURRENCY_SPENT and spend["player_id"] == trade.player_id
        assert spend["new_balance"] == receipt["new_balance"] == player["gold"] < 7
        assert Decimal(str(spend["amount"])) == Decimal(7) - Decimal(str(player["gold"]))
        return packet


async def legacy_item() -> str:
    room = make_mock_room()
    item = await db_content_queries.get_item(SWORD)
    assert item is not None
    await publish_game_event(room, E.ITEM_ACQUIRED, build_item_acquired_payload(item, item_id=SWORD))
    (packet,) = room_rewards(room)
    return packet


async def main() -> None:
    install_paid_call_guard()
    install_test_catalogs()
    try:
        print(
            json.dumps({**await victory_and_quest(), "purchase": await purchase(), "legacyItem": await legacy_item()})
        )
    finally:
        await db.close_all()


if __name__ == "__main__":
    install_session_catalogs()
    with fixed_clock():
        asyncio.run(main())
