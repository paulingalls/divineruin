"""Protect a Choir whose core has yet to be exposed from patron strikes."""

import choir_encounter
from combat_participant import CombatParticipant
from combat_state import CombatState


def verdict_refusal(state: CombatState, target_id: str, *, hidden: set[str], protected: set[str]) -> str | None:
    choir = choir_encounter.read_record(state)
    if choir is not None and target_id == choir["owner_id"] and choir["phase"] != "exposed":
        return "The Choir is protected until its core is exposed."
    return None


def wrath_exclusions(
    state: CombatState, candidates: list[CombatParticipant], *, hidden: set[str], protected: set[str]
) -> tuple[set[str], list[str]]:
    choir = choir_encounter.read_record(state)
    if choir is not None and choir["phase"] != "exposed":
        owners = [foe for foe in candidates if foe.id == choir["owner_id"]]
        return {foe.id for foe in owners}, [f"{foe.name} is protected until its core is exposed." for foe in owners]
    return set(), []
