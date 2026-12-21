"""Protect the Still and its unrevealed anchors from patron strikes."""

from combat_participant import CombatParticipant
from combat_state import CombatState


def verdict_refusal(state: CombatState, target_id: str, *, hidden: set[str], protected: set[str]) -> str | None:
    if target_id in hidden:
        return "An unrevealed Still anchor cannot be judged."
    if target_id in protected:
        return "This foe is protected by the Still's anchors."
    return None


def wrath_exclusions(
    state: CombatState, candidates: list[CombatParticipant], *, hidden: set[str], protected: set[str]
) -> tuple[set[str], list[str]]:
    excluded = set()
    spared = []
    hidden_count = 0
    for foe in candidates:
        if foe.id in protected:
            excluded.add(foe.id)
            if foe.id in hidden:
                hidden_count += 1
            else:
                spared.append(f"{foe.name} is protected by the Still's anchors.")
    if hidden_count:
        spared.append(f"The Still shelters {hidden_count} unrevealed anchor{'' if hidden_count == 1 else 's'}.")
    return excluded, spared
