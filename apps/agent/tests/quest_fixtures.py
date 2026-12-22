"""Set up progress at a chosen point in an authored quest."""

import json

import db


def quest_progress(stages: list[dict], index: int, **data: object) -> dict:
    completed = data.get("status") == "completed"
    return {
        **data,
        "completed_stages": [stage["id"] for stage in stages[: len(stages) if completed else index]],
        **({} if completed else {"stage_id": stages[index]["id"]}),
    }


async def stored_quest_progress(quest_id: str, index: int, *, conn=None, **data: object) -> dict:
    conn = conn or await db.get_pool()
    raw = await conn.fetchval("SELECT data FROM quests WHERE id=$1", quest_id)
    assert raw is not None, f"Test quest {quest_id!r} was not seeded"
    return quest_progress(json.loads(raw)["stages"], index, **data)
