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
from recipes import get_recipe


async def quote(player_id: str, item_id: str) -> None:
    try:
        await load_archetypes()
        await load_god_catalog()
        player = await db_queries.get_player(player_id)
        recipe = await get_recipe("wooden_club")
        if player is None or recipe is None:
            raise RuntimeError("Crafted sale fixture requires a player and the wooden club recipe")
        workspace = recipe["workspace_required"]
        outcome = await resolve_crafting_outcome(
            {
                "parameters": {
                    "recipe_id": recipe["id"],
                    "result_item_id": item_id,
                    "result_item_name": recipe["name"],
                    "dc": recipe["crafting_dc"],
                    "workspace_required": workspace,
                    "workspace_access": [workspace],
                    "crafting_tier": "apprentice",
                    "tainted_materials": False,
                },
            },
            player,
            rng=random.Random(15),
        )
        if not any(option["id"] == "sell" for option in outcome["decision_options"]):
            raise RuntimeError(f"Crafted sale fixture did not offer a sale: {outcome}")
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
