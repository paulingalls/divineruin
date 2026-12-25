"""Preserve each held objective and its relationship to the companion choice."""

import json

from asyncpg import Connection

from release_pin import DM_RELEASE_LEASE, live_releases


def _meeting_relation(beats: list[dict], position: int) -> str:
    for index, beat in enumerate(beats):
        if beat.get("kind") == "companion_meeting":
            return "before" if index < position else "after" if index > position else "current"
    return "absent"


def _refusals(previous: dict, candidate: dict, held: set[str], source: str) -> list[str]:
    old = previous["guided"]["beats"]
    new = candidate.get("guided", {}).get("beats", [])
    old_positions = {beat["id"]: index for index, beat in enumerate(old)}
    new_positions = {beat["id"]: index for index, beat in enumerate(new)}
    refusals = []
    for beat_id in sorted(held):
        label = f"guided scene {previous['id']}/{beat_id} ({source})"
        if beat_id not in new_positions:
            refusals.append(f"{label}: held beat removed")
        elif _meeting_relation(old, old_positions[beat_id]) != _meeting_relation(new, new_positions[beat_id]):
            refusals.append(f"{label}: companion meeting changed relative to held beat")
    return refusals


async def guided_scene_refusals(conn: Connection, scenes: dict[str, dict]) -> list[str]:
    refusals = []
    # A session may release its pin after writing progress, so inspect pins before the rows.
    for release in await live_releases(conn, lease=DM_RELEASE_LEASE):
        rows = await conn.fetch(f"SELECT id, data FROM {release['snapshot_schema']}.scenes WHERE data ? 'guided'")
        for row in rows:
            previous = json.loads(row["data"])
            held = {beat["id"] for beat in previous["guided"]["beats"]}
            refusals.extend(_refusals(previous, scenes.get(row["id"], {}), held, f"live release {release['id']}"))
    rows = await conn.fetch(
        "SELECT state.scene_id, scenes.data, array_agg(DISTINCT state.outcome) AS held "
        "FROM public.scene_state AS state JOIN public.scenes AS scenes ON scenes.id=state.scene_id "
        "WHERE NOT state.closed AND scenes.data ? 'guided' GROUP BY state.scene_id, scenes.data"
    )
    for row in rows:
        refusals.extend(
            _refusals(json.loads(row["data"]), scenes.get(row["scene_id"], {}), set(row["held"]), "open progress")
        )
    return refusals
