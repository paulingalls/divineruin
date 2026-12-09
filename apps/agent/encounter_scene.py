"""Admit authored scene placement before adapting it to combat state."""

from copy import deepcopy
from typing import cast

from combat_movement_cost import validate_rectangle_dimensions
from combat_spatial import number, validate_spatial_relationships
from world_schema import validate_world_row


def validate_scene(encounter: dict) -> dict:
    scene = encounter.get("scene_placement")
    validate_world_row(
        "encounter_template",
        "encounter_templates.json",
        str(encounter.get("id")),
        scene,
        definition="scenePlacement",
        prefix=("scene_placement",),
    )
    scene = cast(dict, scene)
    ids = {enemy["id"] for enemy in encounter["enemies"]}
    if len(ids) != len(encounter["enemies"]) or scene["actors"].keys() != ids:
        raise ValueError("scene_placement must cover every enemy exactly")
    validate_spatial_relationships(
        scene["actors"], scene["locations"], scene["zones"], scene["party_start"], scene["companion_start"]
    )
    for zone in scene["zones"].values():
        number(zone["radius_ft"], "radius")
    for area in scene.get("movement_areas", {}).values():
        if not ids.issuperset(area["excluded_actor_ids"]):
            raise ValueError("Invalid movement area exclusions")
        if area["shape"] == "rectangle":
            validate_rectangle_dimensions(area["min"], area["max"])
        else:
            number(area["radius_ft"], "area radius")
            for value in area["center"].values():
                number(value, "area center")
    return deepcopy(scene)
