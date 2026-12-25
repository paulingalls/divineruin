"""Read the pinned opening and navigate its ordered objectives."""

import db
import db_content_queries
import scene_state
from prompt_world import prompts


async def opening_scene() -> dict | None:
    scene_id = prompts().opening_scene_id
    if scene_id is None:
        return None
    scene = await db_content_queries.get_scene(scene_id)
    if scene is None or "guided" not in scene:
        raise RuntimeError(f"Opening scene {scene_id!r} has no guided definition")
    return scene


def current_and_next(scene: dict, beat_id: str) -> tuple[dict, dict | None]:
    beats = scene["guided"]["beats"]
    for index, beat in enumerate(beats):
        if beat["id"] == beat_id:
            return beat, beats[index + 1] if index + 1 < len(beats) else None
    raise RuntimeError(f"Guided scene {scene['id']!r} has no beat {beat_id!r}")


async def resume_scene(player_id: str) -> tuple[dict, str] | None:
    async with db.transaction() as conn:
        progress = await scene_state.guided_progress(player_id, closed=False, conn=conn)
    if not progress:
        return None
    ((scene_id, beat_id),) = progress
    scene = await db_content_queries.get_scene(scene_id)
    if scene is None:
        raise RuntimeError(f"Missing guided scene {scene_id!r} on return")
    current_and_next(scene, beat_id)
    return scene, beat_id
