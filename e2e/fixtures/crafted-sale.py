import asyncio
import json
import os
import random
import sys
from pathlib import Path

import asyncpg

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "apps" / "agent"))

import db
import db_queries
import pricing_queries
from _gods_content import load_god_catalog
from archetypes import load_archetypes
from combat_events import EventSink
from combat_rewards import RewardChannel, distribute_currency
from crafting_resolution import resolve_crafting_outcome
from db_activity_queries import get_activity


async def quote(activity_id: str, face: str, item_id: str = "") -> None:
    try:
        await load_archetypes()
        await load_god_catalog()
        activity = await get_activity(activity_id)
        if activity is None:
            raise RuntimeError(f"Missing craft {activity_id}")
        player = await db_queries.get_player(activity["player_id"])
        if player is None:
            raise RuntimeError(f"Missing player for {activity_id}")
        if item_id:
            activity["parameters"]["result_item_id"] = item_id
        seed = next(n for n in range(1000) if random.Random(n).randint(1, 20) == int(face))
        outcome = await resolve_crafting_outcome(activity, player, rng=random.Random(seed))
        print(json.dumps(outcome))
    finally:
        await db.close_all()


async def reward(player_id: str) -> None:
    conn = await asyncpg.connect(os.environ["DATABASE_URL"])
    try:
        async with conn.transaction():
            await distribute_currency(
                35,
                [player_id],
                recipient_id=player_id,
                queries=db_queries,
                pricing=pricing_queries,
                conn=conn,
                channel=RewardChannel(EventSink(), None),
            )
            print(conn.get_server_pid(), flush=True)
            if (await asyncio.to_thread(sys.stdin.readline)).strip() != "commit":
                raise RuntimeError("Combat reward transaction did not receive a commit signal")
    finally:
        await conn.close()
        await db.close_all()


if __name__ == "__main__":
    mode, *args = sys.argv[1:]
    if mode == "quote":
        asyncio.run(quote(*args))
    elif mode == "reward":
        asyncio.run(reward(*args))
    else:
        raise ValueError(f"Unknown crafted sale fixture mode: {mode}")
