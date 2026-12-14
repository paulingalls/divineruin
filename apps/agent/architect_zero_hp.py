"""Collapse structures owned by a destroyed Architect."""

import architect_encounter
from session_data import CombatState


def collapse_owned_walls(state: CombatState | None, target_id: str) -> None:
    if state is not None and architect_encounter.is_owner(state, target_id):
        architect_encounter.destroyed(state)
