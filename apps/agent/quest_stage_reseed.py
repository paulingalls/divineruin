"""Compare authored stage edits against players' live quest paths."""

import json
from collections import Counter
from dataclasses import dataclass

import asyncpg

from quest_path import passed_boundary, project_quest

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

    @property
    def refused(self) -> bool:
        return self.outcome not in {"play", "skip"}


def describe_quest_stage_edit(edit: PassedStageEdit) -> str:
    noun = "player" if edit.players == 1 else "players"
    return f"{edit.quest_id}/{edit.stage_id}: {edit.outcome} ({edit.players} {noun})"


def quest_stage_refusal(findings: list[PassedStageEdit]) -> str | None:
    refusals = [describe_quest_stage_edit(edit) for edit in findings if edit.refused]
    return "quest stage edit refusal: " + "; ".join(refusals) if refusals else None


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
        held = {current, progress.get("detour_from", current)}
        if removed := held - positions.keys():
            for stage_id in removed:
                counts[quest_id, stage_id, "removed"] += 1
            continue

        old = previous[quest_id]
        old_ids = {stage["id"] for stage in old["stages"]}
        old_remaining = old_ids
        # A start that raced a removal can stand on a stage the stored quest lacks; a reseed may restore it.
        if held <= old_ids:
            path = project_quest(old, progress, player_id=row["player_id"], quest_id=quest_id)
            old_remaining = {stage["id"] for stage in path["stages"][path["current_stage"] + 1 :]}
        done = set(progress["completed_stages"])
        boundary = passed_boundary(positions, progress)
        for index, stage in enumerate(quests[quest_id]["stages"]):
            stage_id = stage["id"]
            if stage_id == current or stage_id in done:
                continue
            if index > boundary:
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
