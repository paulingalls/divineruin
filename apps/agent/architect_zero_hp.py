"""Collapse structures owned by a destroyed Architect."""

import architect_encounter
from session_data import CombatParticipant, CombatState


def after_destruction(state: CombatState, target: CombatParticipant) -> None:
    if architect_encounter.is_owner(state, target.id):
        architect_encounter.destroyed(state)
