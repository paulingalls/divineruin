"""Quest journal ordering and the state of one silence ladder."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from bg_speech import GuidanceCue
from sanitize import sanitize_for_prompt

GUIDANCE_DELAY = 18.0
COMPANION_LEVEL = 2
JOURNAL_LEVEL = 4


@dataclass(frozen=True)
class QuestObjective:
    quest: dict
    stage: dict

    @property
    def quest_id(self) -> str:
        return self.quest["quest_id"]

    @property
    def summary(self) -> str:
        return f"{sanitize_for_prompt(self.quest['quest_name'])}: {sanitize_for_prompt(self.stage['objective'])}"

    def hint(self, level: int) -> str:
        return sanitize_for_prompt(self.quest["global_hints"][self.stage["id"]][level - 1])


def _recent_first(value: str | None) -> timedelta:
    if value is None:
        return timedelta.max
    return datetime.max.replace(tzinfo=UTC) - datetime.fromisoformat(value)


def stage_npc(stage: dict) -> str | None:
    condition = stage.get("completion_conditions", {})
    return condition["npc"] if condition.get("type") == "npc_interaction" else None


def stage_target_location(stage: dict, npc_locations: dict[str, str | None]) -> str | None:
    npc_id = stage_npc(stage)
    if npc_id is not None and (current := npc_locations[npc_id]) is not None:
        return current
    return stage.get("target_location_id")


def current_stage(quest: dict) -> dict | None:
    stages = quest.get("stages", [])
    index = quest.get("current_stage", 0)
    return stages[index] if 0 <= index < len(stages) else None


def current_objectives(quests: list[dict]) -> list[QuestObjective]:
    return [
        QuestObjective(quest, stage)
        for quest in quests
        if (stage := current_stage(quest)) is not None and stage.get("objective")
    ]


def rank_objectives(quests: list[dict], location_id: str, npc_locations: dict[str, str | None]) -> list[QuestObjective]:
    return sorted(
        current_objectives(quests),
        key=lambda objective: (
            stage_target_location(objective.stage, npc_locations) != location_id,
            objective.quest["type"] != "main",
            _recent_first(objective.quest["updated_at"]),
            objective.quest_id,
        ),
    )


class GuidanceLadder:
    def __init__(self, now: float) -> None:
        self.stages: frozenset[tuple[str, int]] | None = None
        self.focus: str | None = None
        self.level = 0
        self.deadline: float | None = now + GUIDANCE_DELAY
        self.pending: GuidanceCue | None = None

    def observe(self, objectives: list[QuestObjective], now: float) -> bool:
        stages = frozenset((o.quest_id, o.quest.get("current_stage", 0)) for o in objectives)
        changed = self.stages is not None and stages != self.stages
        self.stages = stages
        if changed:
            self.reset(now)
        return changed

    def restart_wait(self, now: float) -> None:
        self.deadline = now + GUIDANCE_DELAY

    def revoke(self) -> None:
        if self.pending is not None:
            self.pending.revoked.set()
            self.pending = None

    def reset(self, now: float) -> None:
        self.revoke()
        self.focus = None
        self.level = 0
        self.restart_wait(now)

    def begin(self, companion_can_act: bool, objectives: list[QuestObjective]) -> tuple[GuidanceCue, QuestObjective]:
        if self.level + 1 == COMPANION_LEVEL and not companion_can_act:
            self.level = COMPANION_LEVEL
        if self.focus is None:
            self.focus = objectives[0].quest_id
        objective = next(o for o in objectives if o.quest_id == self.focus)
        cue = self.pending = GuidanceCue(self.level + 1)
        return cue, objective

    def finish(self, cue: GuidanceCue, played: bool, now: float) -> None:
        if self.pending is not cue:
            return
        self.pending = None
        if played:
            self.level = cue.level
        else:
            # The floor already cleared while the cue was failing, so waiting for another clear would end the ladder.
            self.restart_wait(now)
