"""Check reciprocal scene offers, reports and guaranteed discovery producers."""

from collections import defaultdict
from collections.abc import Callable

from content_retirement import is_retired
from event_rows import active, report_choice


def check_scene_references(indexes: dict, report: Callable, reference: Callable) -> None:
    scenes = indexes["scenes"] or {}
    events_by_scene = defaultdict(list)
    for event in (indexes["events"] or {}).values():
        if "scene_id" in event and active(event):
            events_by_scene[event["scene_id"]].append(event)
    for identity, scene in scenes.items():
        if not is_retired(scene):
            _check_scene_lifecycle(identity, scene, events_by_scene[identity], report)
    for identity, row in (indexes.get("prompt_world") or {}).items():
        if (opening := row.get("opening_scene_id")) is not None:
            reference("prompt_world", identity, "/opening_scene_id", "scenes", opening)
            if opening in scenes and "guided" not in scenes[opening]:
                report("prompt_world", identity, "/opening_scene_id", f"{opening!r} is not a guided scene")
    for identity, row in scenes.items():
        for index, location in enumerate(row.get("hint_locations", ())):
            if not is_retired(row):
                reference("scenes", identity, f"/hint_locations/{index}", "locations", location)
        seen = set()
        meeting = False
        for index, beat in enumerate(row.get("guided", {}).get("beats", ())):
            path = f"/guided/beats/{index}"
            if beat["id"] in seen:
                report("scenes", identity, f"{path}/id", f"duplicate guided beat {beat['id']!r}")
            seen.add(beat["id"])
            if beat.get("kind") == "companion_meeting":
                if meeting:
                    report("scenes", identity, f"{path}/kind", "only one companion meeting is supported")
                meeting = True

    npcs = indexes["npcs"] or {}
    choices = set()
    for identity, row in scenes.items():
        if is_retired(row) or "offer" not in row:
            continue
        choice = report_choice(identity)
        if choice in choices:
            report("scenes", identity, "/id", f"duplicate scene choice {choice!r}")
        choices.add(choice)
        offer = row["offer"]
        for key, target in (
            ("location_id", "locations"),
            ("encounter_id", "encounter_templates"),
            ("reporter_id", "npcs"),
        ):
            reference("scenes", identity, f"/offer/{key}", target, offer[key])
        npc = npcs.get(offer["reporter_id"])
        if npc is not None and identity not in npc.get("scene_reports", {}):
            report(
                "scenes",
                identity,
                "/offer/reporter_id",
                f"{npc['id']!r} has no report for {identity!r}",
            )

    for identity, row in npcs.items():
        if is_retired(row):
            continue
        for scene_id in row.get("scene_reports", {}):
            path = f"/scene_reports/{scene_id}"
            reference("npcs", identity, path, "scenes", scene_id)
            if (scene := scenes.get(scene_id)) is not None and scene.get("offer", {}).get("reporter_id") != identity:
                report(
                    "npcs",
                    identity,
                    path,
                    f"{scene_id!r} does not name {identity!r} as reporter",
                )

    items = indexes["items"] or {}
    for identity, row in (indexes["locations"] or {}).items():
        if is_retired(row):
            continue
        guaranteed = False
        for i, element in enumerate(row.get("hidden_elements", ())):
            if not element.get("guaranteed"):
                continue
            path = f"/hidden_elements/{i}"
            if guaranteed:
                report(
                    "locations",
                    identity,
                    f"{path}/guaranteed",
                    "only one guaranteed discovery is supported",
                )
            if element["id"] in items:
                report(
                    "locations",
                    identity,
                    f"{path}/id",
                    "a guaranteed discovery cannot grant an item",
                )
            guaranteed = True


def _check_scene_lifecycle(identity: str, scene: dict, events: list[dict], report: Callable) -> None:
    actions = {event.get("scene_action") for event in events}
    if "begin" in actions and "close" not in actions:
        report("scenes", identity, "/aftermath", "missing active close event")
    if "offer" not in scene:
        return

    transitions = [event for event in events if "scene_action" not in event]
    for moment, change, label in (
        ("place_left", {"outcome": "withdrew"}, "place_left"),
        ("fight_started", {"outcome": "fought"}, "fight_started"),
        ("fight_ended", {"outcome": "fled"}, "fight_ended flight"),
        ("fight_ended", {"close": True}, "fight_ended close"),
    ):
        if not any(
            event["trigger"]["moments"] == [moment] and event.get("transition") == change for event in transitions
        ):
            report("scenes", identity, "/offer", f"missing active {label} event")
    if scene.get("residue", "").strip() and not any(
        event["trigger"]["moments"] == ["phase_resolved"] and event["once"] for event in transitions
    ):
        report("scenes", identity, "/residue", "missing active phase_resolved event")
