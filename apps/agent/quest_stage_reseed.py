"""Compare authored stage edits against players' live quest paths."""

import json
from collections import Counter
from dataclasses import dataclass

import asyncpg

from quest_path import passed_boundary, project_quest
from release_pin import DM_RELEASE_LEASE, live_releases

_QUEST_PROGRESS = "FROM player_quests WHERE quest_id = ANY($1::text[])"
_ACTIVE = "COALESCE(data->>'status', 'active') = 'active'"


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
        f"SELECT player_id {_QUEST_PROGRESS} AND {_ACTIVE} ORDER BY quest_id, player_id FOR UPDATE",
        quest_ids,
    )


def decision_stages(quest: dict) -> dict[tuple[str, str], str]:
    decisions = {}
    for stage in quest["stages"]:
        condition = stage.get("completion_conditions", {})
        if condition.get("type") == "decision_made":
            decisions[condition["decision"]] = (stage["id"], condition["options"])
    return {(decision, option): stage_id for decision, (stage_id, options) in decisions.items() for option in options}


async def live_quest_refusals(conn: asyncpg.Connection, quests: dict[str, dict]) -> list[str]:
    if not quests:
        return []
    refusals = []
    for release in await live_releases(conn, lease=DM_RELEASE_LEASE):
        stored = await conn.fetch(
            f"SELECT id, data FROM {release['snapshot_schema']}.quests WHERE id = ANY($1::text[])",
            list(quests),
        )
        for row in stored:
            previous = json.loads(row["data"])
            candidate = quests[row["id"]]
            removed = {stage["id"] for stage in previous["stages"]} - {stage["id"] for stage in candidate["stages"]}
            lost_choices = decision_stages(previous).keys() - decision_stages(candidate).keys()
            if removed or lost_choices:
                identities = sorted(removed) + [f"{decision}={option}" for decision, option in sorted(lost_choices)]
                refusals.append(
                    f"quest {row['id']} in content release {release['id']} still has a live DM session "
                    f"that can write {', '.join(identities)}. Retry after its session cap."
                )
    return refusals


async def passed_stage_edits(conn: asyncpg.Connection, quests: dict[str, dict]) -> list[PassedStageEdit]:
    """Report stage edits without writes or locks, including in a read-only transaction."""
    stored = await conn.fetch("SELECT id, data FROM quests WHERE id = ANY($1::text[])", list(quests))
    previous = {row["id"]: json.loads(row["data"]) for row in stored}
    changed = {
        quest_id: {stage["id"]: index for index, stage in enumerate(quest["stages"])}
        for quest_id, quest in quests.items()
        if quest_id in previous and quest["stages"] != previous[quest_id]["stages"]
    }
    lost_decisions = {}
    for quest_id in changed:
        current_decisions = decision_stages(quests[quest_id])
        lost_decisions[quest_id] = {
            choice: stage_id
            for choice, stage_id in decision_stages(previous[quest_id]).items()
            if choice not in current_decisions
        }
    progress_rows = await conn.fetch(
        f"SELECT quest_id, player_id, data, {_ACTIVE} AS active "
        f"{_QUEST_PROGRESS} AND ({_ACTIVE} OR data ? 'decisions')",
        list(changed),
    )
    counts: Counter[tuple[str, str, str]] = Counter()
    for row in progress_rows:
        quest_id = row["quest_id"]
        progress = json.loads(row["data"])
        for decision, option in progress.get("decisions", {}).items():
            if stage_id := lost_decisions[quest_id].get((decision, option)):
                counts[quest_id, stage_id, f"missing remembered decision {decision}={option}"] += 1
        if not row["active"]:
            continue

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
