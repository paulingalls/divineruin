"""Validate references and report intentional holds on authored events."""

from functools import partial

from world_content_references import admit_reference

from event_rows import active


def check_event_rows(indexes, report, notices, requirements, unplayable: set[str]) -> None:
    for identity, row in (indexes["events"] or {}).items():
        if row["type"] != "economic" and "held" in row:
            notices.append(f"events.json: {identity}: /held: {row['held']}")
        if not active(row):
            continue
        reference = partial(admit_reference, indexes, report, "events", identity, requirements=requirements)
        trigger = row["trigger"]
        if isinstance(trigger, dict):
            if "location_id" in trigger:
                reference("/trigger/location_id", trigger["location_id"], "locations", "location")
            if "encounter_id" in trigger:
                reference("/trigger/encounter_id", trigger["encounter_id"], "encounter_templates", "encounter")
        if "scene_id" in row:
            scene_id = row["scene_id"]
            if reference("/scene_id", scene_id, "scenes", "scene"):
                scene = indexes["scenes"][scene_id]
                if action := row.get("scene_action"):
                    field = "instructions" if action == "begin" else "aftermath"
                    if not scene.get(field, "").strip():
                        report("events", identity, "/scene_id", f"scene {scene_id!r} has no {field}")
                    continue
                if "offer" not in scene:
                    report("events", identity, "/scene_id", f"scene {scene_id!r} has no offer")
                if row["once"] and not scene.get("residue", "").strip():
                    report("events", identity, "/scene_id", f"scene {scene_id!r} has no residue")
            continue
        instructions = row["dm_instructions"]
        if "encounter_id" in instructions:
            report("events", identity, "/dm_instructions/encounter_id", "encounters belong to the trigger")
        for index, sound in enumerate(instructions.get("sound_effects", [])):
            path = f"/dm_instructions/sound_effects/{index}"
            if reference(path, sound, "audio_manifest", "sound"):
                entry = indexes["audio_manifest"][sound]
                if entry["kind"] not in {"sfx", "texture"} or sound in unplayable:
                    report("events", identity, path, f"cannot play sound {sound!r}")
