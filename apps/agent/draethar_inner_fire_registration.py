"""Own Inner Fire spends and held concentration saves."""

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
    used = record.get("used_by")
    if not isinstance(used, list) or not used:
        raise ValueError("used_by must be a nonempty list of player ids")
    if any(not isinstance(actor, str) or not actor for actor in used):
        raise ValueError("used_by must contain only nonempty player ids")
    if len(set(used)) != len(used):
        raise ValueError("used_by must contain unique player ids")
    if "continuation" not in record:
        return
    cursor = record["continuation"]
    if not isinstance(cursor, dict):
        raise ValueError("continuation must be an object")
    actor_id = cursor.get("player_id")
    if not isinstance(actor_id, str) or not actor_id:
        raise ValueError("player_id must name the caster")
    if actor_id not in used:
        raise ValueError("continuation.player_id must be in used_by")
    for field in ("facts", "steps"):
        if not isinstance(cursor.get(field), dict):
            raise ValueError(f"{field} must be an object")


def spent(state: CombatState, actor_id: str) -> bool:
    return actor_id in state.ability_records.get(KEY, {}).get("used_by", ())


def record_spend(state: CombatState, actor_id: str, *, held: bool, facts: dict, steps: dict) -> None:
    record = state.ability_records.setdefault(KEY, {"used_by": []})
    record["used_by"].append(actor_id)
    if held:
        record["continuation"] = {"player_id": actor_id, "facts": facts, "steps": steps}


def continuation(state: CombatState) -> dict:
    return state.ability_records[KEY]["continuation"]


def pending(state: CombatState, actor_id: str | None = None) -> bool:
    cursor = state.ability_records.get(KEY, {}).get("continuation")
    return cursor is not None and (actor_id is None or cursor["player_id"] == actor_id)


def clear_continuation(state: CombatState, actor_id: str) -> None:
    if pending(state, actor_id):
        del state.ability_records[KEY]["continuation"]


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


def _restore_scene(state: CombatState, retained: CombatState) -> None:
    record = retained.ability_records.get(KEY)
    if record is not None:
        state.ability_records[KEY] = {"used_by": list(record["used_by"])}


def register() -> AbilityRegistration:
    return AbilityRegistration(
        key=KEY,
        continuation=AbilityContinuation(_validate, pending, clear_continuation, _resume),
        legacy_combat_keys={
            "inner_fire_continuation": "103",
            "inner_fire_used_by": "103",
            "draethar_inner_fire_used": "103",
        },
        restore_scene=_restore_scene,
        combat_activation_prompt=f"""a Draethar's Inner Fire (activate "{KEY}")""",
    )
