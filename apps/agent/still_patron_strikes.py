"""Protect the Still and its unrevealed anchors from patron strikes."""

import still_encounter
from combat_participant import CombatParticipant
from combat_state import CombatState


def verdict_refusal(state: CombatState, target_id: str) -> str | None:
    if target_id in still_encounter.hidden_ids(state):
        return "An unrevealed Still anchor cannot be judged."
    if target_id in still_encounter.protected_ids(state):
        return "This foe is protected by the Still's anchors."
    return None


def wrath_exclusions(state: CombatState, candidates: list[CombatParticipant]) -> tuple[set[str], list[str]]:
    hidden = still_encounter.hidden_ids(state)
    protected = still_encounter.protected_ids(state)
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
