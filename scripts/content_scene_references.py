"""Check reciprocal scene offers, reports and guaranteed discovery producers."""

from collections.abc import Callable

from content_retirement import is_retired
from event_rows import report_choice


def check_scene_references(indexes: dict, report: Callable, reference: Callable) -> None:
    scenes = indexes["scenes"] or {}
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
