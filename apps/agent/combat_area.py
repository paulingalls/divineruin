"""Target and resolve hostile area actions against committed combat geometry."""

from dataclasses import replace

import combat_spatial
import encounter_action_registry
from combat_action_availability import begin_execution
from combat_enemy_action import resolve_save_damage_action
from combat_structures import blocking_wall


def is_area(action: dict) -> bool:
    return action.get("type") == "area" and (action.get("resolution") == "save" or action.get("shape") == "cone")


def require_targets(state, actor, action, declaration):
    spatial = combat_spatial.require_spatial(state)
    origin = combat_spatial.position(spatial, actor.id)
    aim = combat_spatial.position(spatial, declaration.target_id) if action.get("shape") == "cone" else None
    if aim is not None:
        combat_spatial.axis_projection(origin, aim, origin)
    return [
        p
        for p in state.participants
        if p.id != actor.id
        and not p.is_fallen
        and not p.is_dead
        and (
            combat_spatial.in_cone(origin, aim, combat_spatial.position(spatial, p.id), action["reach"])
            if aim is not None
            else combat_spatial.inside(origin, combat_spatial.position(spatial, p.id), action["reach"])
        )
        and blocking_wall(
            state, spatial, origin, combat_spatial.position(spatial, p.id), target_id=p.id, physical=False
        )
        is None
    ]


async def resolve_area(session, state, actor, action, declaration, *, progress=None, head=None, **deps):
    deps.setdefault("reaction_save_advantage", False)
    steps = progress.steps if progress is not None else {}
    if "targets" not in steps:
        prepared = encounter_action_registry.prepare_area(state, actor, action, declaration, head)
        if prepared is not None:
            action, steps["targets"] = prepared
        else:
            steps["targets"] = [target.id for target in require_targets(state, actor, action, declaration)]
            action = begin_execution(state, actor, action, declaration, head)
        steps["results"] = []
    results = steps["results"]
    for target_id in steps["targets"][len(results) :]:
        result = await resolve_save_damage_action(
            session,
            actor,
            replace(declaration, target_id=target_id),
            action,
            state=state,
            progress=progress.scope("target") if progress is not None else None,
            **deps,
        )
        if progress is not None:
            if progress.paused:
                return {}
            steps.pop("target", None)
        results.append({"target_id": target_id, **result})
    return {"actor_id": actor.id, "resolved": True, "action": action["name"], "targets": results}
