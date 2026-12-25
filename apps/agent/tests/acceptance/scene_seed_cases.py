"""Create independent dangling references in a fixture seed attempt."""

import importlib
import json
from pathlib import Path

import pytest
from acceptance.content_plan_state import read_catalog, write_catalog


def author_scene_errors(pack: Path) -> tuple[str, ...]:
    scenes = read_catalog(pack, "scenes")
    scene = next(row for row in scenes if row["id"] == "fixture_lookout_scene")
    scene["offer"].update(
        location_id="absent_room",
        encounter_id="absent_encounter",
        reporter_id="absent_reporter",
        condition={"player_flag": "absent_discovery.discovered"},
    )
    # A second scene whose choice id collides and whose reporter has no lines for it.
    twin = json.loads(json.dumps(scene)) | {"id": "scene_fixture_lookout_scene"}
    twin["offer"]["reporter_id"] = "fixture_artisan"
    scenes.append(twin)
    write_catalog(pack, "scenes", scenes)
    events = read_catalog(pack, "events")
    next(row for row in events if row["id"] == "fixture_lookout_scene_engagement")["scene_id"] = "absent_scene"
    next(row for row in events if row["id"] == "fixture_lookout_scene_flight")["transition"]["outcome"] = (
        "absent_outcome"
    )
    write_catalog(pack, "events", events)
    npcs = read_catalog(pack, "npcs")
    guide = next(row for row in npcs if row["id"] == "fixture_guide")
    guide["scene_reports"]["absent_scene"] = guide["scene_reports"].pop("fixture_lookout_scene")
    lines = guide["scene_reports"]["absent_scene"]
    next(row for row in npcs if row["id"] == "fixture_lamplighter")["scene_reports"] = {"fixture_lookout_scene": lines}
    write_catalog(pack, "npcs", npcs)
    locations = read_catalog(pack, "locations")
    path = next(row for row in locations if row["id"] == "fixture_path")
    path["hidden_elements"].append(path["hidden_elements"][0] | {"id": "chain_shirt"})
    write_catalog(pack, "locations", locations)
    return (
        "scenes.json: fixture_lookout_scene: /offer/location_id",
        "scenes.json: fixture_lookout_scene: /offer/encounter_id",
        "scenes.json: fixture_lookout_scene: /offer/reporter_id",
        "scenes.json: fixture_lookout_scene: /offer/condition/player_flag",
        "events.json: fixture_lookout_scene_engagement: /scene_id",
        "events.json: fixture_lookout_scene_flight: /transition",
        "npcs.json: fixture_guide: /scene_reports/absent_scene",
        "scenes.json: scene_fixture_lookout_scene: /id: duplicate scene choice",
        "scenes.json: scene_fixture_lookout_scene: /offer/reporter_id: 'fixture_artisan' has no report",
        "npcs.json: fixture_lamplighter: /scene_reports/fixture_lookout_scene",
        "locations.json: fixture_path: /hidden_elements/1/guaranteed",
        "locations.json: fixture_path: /hidden_elements/1/id: a guaranteed discovery cannot grant an item",
    )


def author_opening_error(pack: Path, change: str) -> str:
    scenes = read_catalog(pack, "scenes")
    scene = next(row for row in scenes if row["id"] == "fixture_opening")
    path = pack / "prompt_world.json"
    world = json.loads(path.read_text())
    beats = scene["guided"]["beats"]
    if change in ("unknown", "ordinary"):
        world["opening_scene_id"] = "missing_opening" if change == "unknown" else "fixture_bell_scene"
        path.write_text(json.dumps(world))
        return "prompt_world.json: prompt_world: /opening_scene_id:"
    if change == "empty":
        beats.clear()
        field = "/guided/beats:"
    elif change == "duplicate":
        beats[1]["id"] = beats[0]["id"]
        field = "/guided/beats/1/id: duplicate guided beat"
    else:
        beats[1]["kind"] = "companion_meeting"
        field = "/guided/beats/1/kind: only one companion meeting"
    write_catalog(pack, "scenes", scenes)
    return f"scenes.json: fixture_opening: {field}"


def assert_opening_error(pack: Path, change: str, capsys: pytest.CaptureFixture[str]) -> str:
    diagnostic = author_opening_error(pack, change)
    assert importlib.import_module("content_check").main() == 1
    assert diagnostic in capsys.readouterr().out
    return diagnostic
