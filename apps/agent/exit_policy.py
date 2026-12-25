"""Deterministic requirements for places and ways into them."""

from collections.abc import Collection, Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any

from encounter_stance import reputation_threshold
from quest_path import passed_boundary

Requirement = Mapping[str, Any]


@dataclass(frozen=True)
class ExitFacts:
    flags: Collection[str]
    items: Collection[str]
    level: int = 0
    quests: Mapping[str, dict] = field(default_factory=dict)
    reputation: Mapping[str, int] = field(default_factory=dict)
    scenes: Mapping[str, str] = field(default_factory=dict)
    has_active_quest: bool = False


@dataclass(frozen=True)
class GateFacts:
    members: Mapping[str, ExitFacts] = field(default_factory=dict)
    world: Collection[str] = ()
    beats: Collection[str] = ()
    quest_stages: Mapping[str, list[str]] = field(default_factory=dict)
    faction_tiers: Mapping[str, dict] = field(default_factory=dict)


def requirement_leaves(requirement: Requirement, path: str = "") -> Iterator[tuple[str, str, Any]]:
    kind, value = next(iter(requirement.items()))
    path = f"{path}/{kind}"
    if kind in ("any", "all"):
        for index, child in enumerate(value):
            yield from requirement_leaves(child, f"{path}/{index}")
    else:
        yield path, kind, value


def _personal_leaf(kind: str, value: Any, member: ExitFacts, facts: GateFacts) -> bool:
    match kind:
        case "player_flag":
            return value in member.flags
        case "item":
            return value in member.items
        case "level_at_least":
            return member.level >= value
        case "quest_completed":
            return member.quests.get(value, {}).get("status") == "completed"
        case "quest_stage":
            quest = value["quest"]
            progress = member.quests.get(quest)
            if progress is None:
                return False
            if progress.get("status") == "completed":
                return True
            positions = {stage: index for index, stage in enumerate(facts.quest_stages[quest])}
            return passed_boundary(positions, progress) >= positions[value["stage"]]
        case "faction_tier":
            faction = value["faction"]
            threshold = reputation_threshold(facts.faction_tiers[faction], value["tier"])
            return member.reputation.get(faction, 0) >= threshold
        case _:
            raise ValueError(f"Unknown gate requirement {kind!r}")


def exit_allowed(requirement: Requirement | None, facts: GateFacts, *, primary_id: str | None = None) -> bool:
    if requirement is None:
        return True
    kind, value = next(iter(requirement.items()))
    match kind:
        case "any":
            return any(exit_allowed(child, facts, primary_id=primary_id) for child in value)
        case "all":
            return all(exit_allowed(child, facts, primary_id=primary_id) for child in value)
        case "scene_state" | "no_active_quest":
            if primary_id is None:
                raise ValueError(f"{kind} requires a primary player")
            member = facts.members.get(primary_id)
            if member is None:
                return False
            if kind == "no_active_quest":
                return not member.has_active_quest
            return member.scenes.get(value["scene"], "never") == value["state"]
        case "quest_stage_exact":
            if primary_id is None:
                raise ValueError("quest_stage_exact requires a primary player")
            member = facts.members.get(primary_id)
            progress = member.quests.get(value["quest"], {}) if member else {}
            return progress.get("status") != "completed" and progress.get("stage_id") == value["stage"]
        case "world_flag":
            return value in facts.world
        case "beat":
            return value in facts.beats
        case _:
            return any(_personal_leaf(kind, value, member, facts) for member in facts.members.values())


def way_gates(edge: dict | None, destination: dict | None) -> Iterator[dict]:
    for row in (destination, edge):
        if row is not None and "requires" in row:
            yield row


def blocking_gate(edge: dict | None, destination: dict | None, facts: GateFacts) -> dict | None:
    for gate in way_gates(edge, destination):
        if not exit_allowed(gate["requires"], facts):
            return gate
    return None
