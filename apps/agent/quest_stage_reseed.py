"""Compare authored stage edits against players' live quest paths."""

import json
from collections import Counter
from dataclasses import dataclass

import asyncpg

from quest_path import project_quest

_ACTIVE_PROGRESS = """
    FROM player_quests
    WHERE quest_id = ANY($1::text[]) AND COALESCE(data->>'status', 'active') = 'active'
"""


@dataclass(frozen=True)
class PassedStageEdit:
    quest_id: str
    stage_id: str
    outcome: str
    players: int


async def lock_quest_progress(conn: asyncpg.Connection, quest_ids: list[str]) -> None:
    await conn.fetch(
        "SELECT player_id " + _ACTIVE_PROGRESS + " ORDER BY quest_id, player_id FOR UPDATE",
        quest_ids,
    )


async def passed_stage_edits(conn: asyncpg.Connection, quests: dict[str, dict]) -> list[PassedStageEdit]:
    """Report stage edits without writes or locks, including in a read-only transaction."""
    stored = await conn.fetch("SELECT id, data FROM quests WHERE id = ANY($1::text[])", list(quests))
    previous = {row["id"]: json.loads(row["data"]) for row in stored}
    changed = {
        quest_id: {stage["id"]: index for index, stage in enumerate(quest["stages"])}
        for quest_id, quest in quests.items()
        if quest_id in previous and quest["stages"] != previous[quest_id]["stages"]
    }
    progress_rows = await conn.fetch("SELECT quest_id, player_id, data " + _ACTIVE_PROGRESS, list(changed))
    counts: Counter[tuple[str, str, str]] = Counter()
    for row in progress_rows:
        quest_id = row["quest_id"]
        progress = json.loads(row["data"])
        current = progress["stage_id"]
        positions = changed[quest_id]
        if current not in positions:
            counts[quest_id, current, "removed"] += 1
            continue

        old = previous[quest_id]
        path = project_quest(old, progress, player_id=row["player_id"], quest_id=quest_id)
        old_remaining = {stage["id"] for stage in path["stages"][path["current_stage"] + 1 :]}
        old_ids = {stage["id"] for stage in old["stages"]}
        done = set(progress["completed_stages"])
        for stage in quests[quest_id]["stages"][: positions[current]]:
            stage_id = stage["id"]
            if stage_id in done:
                continue
            outcome = stage.get("when_passed")
            if outcome is None and (stage_id not in old_ids or stage_id in old_remaining):
                outcome = "unanswered"
            if outcome is not None:
                counts[quest_id, stage_id, outcome] += 1

    def order(entry: tuple[str, str, str]) -> tuple[str, int, str]:
        quest_id, stage_id, _ = entry
        return quest_id, changed[quest_id].get(stage_id, len(changed[quest_id])), stage_id

    return [PassedStageEdit(*entry, counts[entry]) for entry in sorted(counts, key=order)]
