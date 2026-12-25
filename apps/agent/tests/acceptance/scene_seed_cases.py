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
        condition={
            "all": [
                {"player_flag": "absent_discovery.discovered"},
                {"scene_state": {"scene": "fixture_opening", "state": "closed"}},
            ]
        },
    )
    # A second scene whose choice id collides and whose reporter has no lines for it.
    twin = json.loads(json.dumps(scene)) | {"id": "scene_fixture_lookout_scene"}
    twin["offer"]["reporter_id"] = "fixture_artisan"
    twin.pop("residue")
    scenes.append(twin)
    bell = next(row for row in scenes if row["id"] == "fixture_bell_scene")
    bell["instructions"] = "Listen to the bell."
    scene["hint_locations"] = ["absent_hint_place"]
    write_catalog(pack, "scenes", scenes)
    events = read_catalog(pack, "events")
    residue = next(row for row in events if row["id"] == "fixture_lookout_scene_residue")
    events.append(residue | {"id": "fixture_blank_residue", "scene_id": twin["id"]})
    bell_event = next(row for row in events if row["id"] == "fixture_bell_event")
    bell_event["dm_instructions"].update(
        encounter_id="fixture_bell_encounter",
        sound_effects=["dungeon_ancient_hum"],
    )
    next(row for row in events if row["id"] == "fixture_lookout_scene_engagement")["scene_id"] = "absent_scene"
    next(row for row in events if row["id"] == "fixture_lookout_scene_flight")["transition"]["outcome"] = (
        "absent_outcome"
    )
    for kind in ("withdrawal", "victory", "residue"):
        row = next(row for row in events if row["id"] == f"fixture_lookout_scene_{kind}")
        if kind == "victory":
            row["retired"] = {}
        else:
            events.remove(row)
    events.append(
        {
            "id": "fixture_unfinished_scene",
            "name": "Bell arrival",
            "type": "scripted",
            "scope": "per_player",
            "once": True,
            "scene_id": "fixture_bell_scene",
            "scene_action": "begin",
            "trigger": {"moments": ["place_entered"], "location_id": "fixture_quay"},
            "world_effects": [],
        }
    )
    events.append(
        {
            "id": "fixture_bell_aftermath",
            "name": "Bell aftermath",
            "type": "scripted",
            "scope": "per_player",
            "once": True,
            "scene_id": "fixture_opening",
            "scene_action": "close",
            "trigger": {"moments": ["fight_ended"], "location_id": "fixture_quay", "encounter_id": "absent_fight"},
            "world_effects": ["start_quest:absent_quest", "grant_item:absent_item"],
        }
    )
    # Settlement reads none of these on a whisper, so an accepted row would drop them in silence.
    events.append(
        {
            "id": "fixture_stray_whisper",
            "name": "Stray whisper",
            "type": "god_whisper",
            "scope": "per_world",
            "once": True,
            "trigger": {"moments": ["place_entered"], "condition": {"world_flag": "fixture_bell_rung"}},
            "description": "The bell hums.",
            "dm_instructions": {"mood": "awe", "key_beats": []},
            "world_effects": ["set_flag:fixture_bell_rung:true"],
        }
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
    direction, edge = next(iter(path["exits"].items()))
    edge.update(
        requires={"all": [{"no_active_quest": True}]},
        blocked_hint="The gate stays shut.",
        open_hint="The gate swings open.",
    )
    write_catalog(pack, "locations", locations)

    quests = read_catalog(pack, "quests")
    quest = next(row for row in quests if row["id"] == "fixture_bell")
    quest["prerequisite"] = {"all": [{"scene_state": {"scene": "fixture_opening", "state": "closed"}}]}
    write_catalog(pack, "quests", quests)
    return (
        "scenes.json: fixture_lookout_scene: /offer/location_id",
        "scenes.json: fixture_lookout_scene: /offer/encounter_id",
        "scenes.json: fixture_lookout_scene: /offer/reporter_id",
        "scenes.json: fixture_lookout_scene: /offer/condition/all/0/player_flag",
        "scenes.json: fixture_lookout_scene: /offer/condition/all/1/scene_state: scene_state requires an event condition",
        f"locations.json: fixture_path: /exits/{direction}/requires/all/0/no_active_quest: no_active_quest requires an event condition",
        "quests.json: fixture_bell: /prerequisite/all/0/scene_state: scene_state requires an event condition",
        "events.json: fixture_blank_residue: /scene_id: scene 'scene_fixture_lookout_scene' has no residue",
        "events.json: fixture_bell_event: /dm_instructions/encounter_id: encounters belong to the trigger",
        "events.json: fixture_bell_event: /dm_instructions/sound_effects/0: cannot play sound 'dungeon_ancient_hum'",
        "events.json: fixture_lookout_scene_engagement: /scene_id",
        "events.json: fixture_lookout_scene_flight: /transition",
        "events.json: fixture_bell_aftermath: /scene_id: scene 'fixture_opening' has no aftermath",
        "events.json: fixture_bell_aftermath: world_effects[0]: unknown quest 'absent_quest'",
        "events.json: fixture_bell_aftermath: world_effects[1]: unknown item 'absent_item'",
        "events.json: fixture_stray_whisper: /scope",
        "events.json: fixture_stray_whisper: /trigger/moments",
        "events.json: fixture_stray_whisper: /trigger/condition",
        "events.json: fixture_stray_whisper: /world_effects",
        "scenes.json: fixture_lookout_scene: /hint_locations/0: unknown locations reference 'absent_hint_place'",
        "npcs.json: fixture_guide: /scene_reports/absent_scene",
        "scenes.json: scene_fixture_lookout_scene: /id: duplicate scene choice",
        "scenes.json: scene_fixture_lookout_scene: /offer/reporter_id: 'fixture_artisan' has no report",
        "npcs.json: fixture_lamplighter: /scene_reports/fixture_lookout_scene",
        "scenes.json: fixture_lookout_scene: /offer: missing active place_left event",
        "scenes.json: fixture_lookout_scene: /offer: missing active fight_started event",
        "scenes.json: fixture_lookout_scene: /offer: missing active fight_ended flight event",
        "scenes.json: fixture_lookout_scene: /offer: missing active fight_ended close event",
        "scenes.json: fixture_lookout_scene: /residue: missing active phase_resolved event",
        "scenes.json: fixture_bell_scene: /aftermath: missing active close event",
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
