"""Project authored quest stages onto one player's durable progress."""


def passed_stage(positions: dict[str, int], progress: dict) -> str:
    current = progress["stage_id"]
    return max(current, progress.get("detour_from", current), key=positions.__getitem__)


def passed_boundary(positions: dict[str, int], progress: dict) -> int:
    """Return the authored position behind which an unplayed stage counts as passed."""
    return positions[passed_stage(positions, progress)]


def project_quest(quest: dict, progress: dict, *, player_id: str, quest_id: str) -> dict:
    authored = quest["stages"]
    by_id = {stage["id"]: stage for stage in authored}
    current_id = progress.get("stage_id")
    if current_id not in by_id:
        raise ValueError(f"Player {player_id!r} quest {quest_id!r} has missing current stage {current_id!r}")
    detour_from = progress.get("detour_from", current_id)
    if detour_from not in by_id:
        raise ValueError(f"Player {player_id!r} quest {quest_id!r} has missing detour stage {detour_from!r}")

    completed = progress["completed_stages"]
    done = set(completed)
    prefix = [by_id[stage_id] for stage_id in completed if stage_id in by_id]
    current = authored.index(by_id[current_id])
    boundary = passed_boundary({stage["id"]: index for index, stage in enumerate(authored)}, progress)
    remaining = [
        stage
        for index, stage in enumerate(authored)
        if index != current and stage["id"] not in done and (index > boundary or stage.get("when_passed") == "play")
    ]
    stages = [*prefix, authored[current], *remaining]
    positions = {stage["id"]: index for index, stage in enumerate(stages)}
    scene_graph = []
    for entry in quest.get("scene_graph", []):
        refs = [
            positions[authored[index]["id"]]
            for index in entry.get("stage_refs", [])
            if authored[index]["id"] in positions
        ]
        if refs:
            scene_graph.append({**entry, "stage_refs": refs})
    visible = [{key: value for key, value in stage.items() if key != "when_passed"} for stage in stages]
    return {**quest, "stages": visible, "current_stage": len(prefix), "scene_graph": scene_graph}


def record_stage(
    quest: dict,
    progress: dict | None,
    *,
    player_id: str,
    quest_id: str,
    finished_id: str | None,
    primary_next: str | None,
) -> dict:
    if progress is not None and (finished_id is None or finished_id in progress["completed_stages"]):
        return progress

    data = {**(progress or {}), "quest_name": quest.get("name", quest_id)}
    completed = list(data.get("completed_stages", []))
    if finished_id is not None:
        completed.append(finished_id)
    data["completed_stages"] = completed

    next_id = primary_next
    if progress is not None:
        if progress.get("status") == "completed":
            return data
        next_id = progress["stage_id"]
        if next_id == finished_id:
            path = project_quest(quest, progress, player_id=player_id, quest_id=quest_id)
            remaining = path["stages"][path["current_stage"] + 1 :]
            next_id = remaining[0]["id"] if remaining else None
            data.pop("detour_from", None)
            if next_id is not None:
                positions = {stage["id"]: index for index, stage in enumerate(quest["stages"])}
                left = passed_stage(positions, progress)
                if positions[next_id] < positions[left]:
                    data["detour_from"] = left

    if next_id is None:
        data.pop("stage_id", None)
        data.pop("detour_from", None)
        data["status"] = "completed"
    else:
        data["stage_id"] = next_id
    return data
