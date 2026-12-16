"""Persist and dispatch the held concentration save owned by Inner Fire."""

from __future__ import annotations

from types import ModuleType
from typing import TYPE_CHECKING

from ability_combat_registry import AbilityContinuation
from ability_registry import AbilityRegistration

if TYPE_CHECKING:
    from check_resolution import D20CheckCore
    from combat_state import CombatState
    from session_data import SessionData

KEY = "draethar_inner_fire"


def _validate(record: dict, _data: dict) -> None:
    actor_id = record.get("player_id")
    if not isinstance(actor_id, str) or not actor_id:
        raise ValueError("player_id must name the caster")
    for field in ("facts", "steps"):
        if not isinstance(record.get(field), dict):
            raise ValueError(f"{field} must be an object")


def _pending(state: CombatState, actor_id: str | None) -> bool:
    record = state.ability_records.get(KEY)
    return record is not None and (actor_id is None or record["player_id"] == actor_id)


def _clear(state: CombatState, actor_id: str) -> None:
    if _pending(state, actor_id):
        del state.ability_records[KEY]


async def _resume(
    session: SessionData,
    *,
    db_mod: ModuleType,
    queries: ModuleType,
    mutations: ModuleType,
    concentration_break_mod: ModuleType,
    kept: D20CheckCore | None = None,
) -> dict:
    from draethar_inner_fire import resume_inner_fire

    return await resume_inner_fire(
        session,
        db_mod=db_mod,
        queries=queries,
        mutations=mutations,
        concentration_break_mod=concentration_break_mod,
        kept=kept,
    )


def register() -> AbilityRegistration:
    return AbilityRegistration(
        key=KEY,
        continuation=AbilityContinuation(_validate, _pending, _clear, _resume),
        legacy_combat_keys={"inner_fire_continuation": "103"},
    )
