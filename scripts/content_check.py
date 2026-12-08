"""Collect authored content reference failures without connecting to a database."""

# ruff: noqa: E402

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

from content_audio import AUDIO_CATALOGS, check_ambience, validate_audio

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "apps" / "agent"))

from loot_validation import loot_table_errors

from combat_spatial import validate_scene
from creature_schema import validate_creature_stat_block
from encounter_references import encounter_reference_errors
from terrain import region_type
from voices import VOICES
from world_effect_targets import is_valid_disposition_target
from world_regions import REGION_IDS

WORLD_CATALOGS = (
    "locations",
    "npcs",
    "scenes",
    "quests",
    "items",
    "encounter_templates",
    "creatures",
    "companions",
    "factions",
    "loot_tables",
    "gathering_nodes",
    "materials_catalog",
)
CONTENT_CATALOGS = (*WORLD_CATALOGS, *AUDIO_CATALOGS)
Snapshot = dict[str, Any]
EntityIndex = dict[str, dict[str, Any]]


def load_tree(directory: Path) -> tuple[Snapshot, list[str]]:
    rows: Snapshot = {}
    errors: list[str] = []
    for path in sorted(directory.glob("*.json")):
        try:
            rows[path.name] = json.loads(path.read_text())
        except (OSError, UnicodeError, json.JSONDecodeError) as error:
            errors.append(f"{path.name}: <file>: data: {error}")
    return rows, errors


class ReferenceCheck:
    def __init__(self, rows: Snapshot) -> None:
        self.errors: list[str] = []
        self.notices: list[str] = []
        self.indexes = {name: self.index(name, rows.get(f"{name}.json")) for name in CONTENT_CATALOGS}

    def error(self, name: str, entity: str, field: str, message: str) -> None:
        self.errors.append(f"{name}.json: {entity}: {field}: {message}")

    def index(self, name: str, rows: object) -> EntityIndex | None:
        if not isinstance(rows, list) or not rows:
            self.error(name, "<file>", "data", "expected nonempty reference corpus")
            return None
        result: EntityIndex = {}
        for i, row in enumerate(rows):
            entity = row.get("id") if isinstance(row, dict) else None
            if not isinstance(entity, str) or not entity.strip():
                self.error(name, f"<row {i}>", "id", "expected nonempty string")
            elif entity in result:
                self.error(name, entity, "id", f"duplicate id at row {i}")
            else:
                result[entity] = row
        return result or None

    def entities(self, name: str) -> EntityIndex:
        return self.indexes[name] or {}

    def reference(self, name: str, entity: str, field: str, value: object, target: str, label: str) -> bool:
        index = self.indexes[target]
        if index is None:
            return False
        if not isinstance(value, str) or value not in index:
            self.error(name, entity, field, f"unknown {label} {value!r}")
            return False
        return True

    def locations(self) -> None:
        name = "locations"
        locations = self.entities(name)
        for entity, row in locations.items():

            def error(field: str, message: str, entity: str = entity) -> None:
                self.error(name, entity, field, message)

            def notice(field: str, message: str, entity: str = entity) -> None:
                self.notices.append(f"{name}.json: {entity}: {field}: {message}")

            region = row.get("region")
            if not isinstance(region, str) or region not in REGION_IDS:
                error("region", f"unknown region {region!r}")
            terrain = row.get("terrain")
            if not isinstance(terrain, str):
                error("terrain", f"must be a string, got {terrain!r}")
            else:
                try:
                    owner = region_type(terrain)
                except ValueError as problem:
                    error("terrain", str(problem))
                else:
                    if row.get("region_type") != owner:
                        error(
                            "region_type",
                            f"terrain {terrain!r} requires {owner!r}, got {row.get('region_type')!r}",
                        )
            if row.get("default_scene") is not None:
                self.reference(
                    name,
                    entity,
                    "default_scene",
                    row["default_scene"],
                    "scenes",
                    "scene",
                )
            check_ambience(self.indexes["audio_manifest"], row, error, notice)
            resources = row.get("resource_table")
            if resources is not None and not isinstance(resources, dict):
                error("resource_table", "expected an object")
            for rarity, materials in resources.items() if isinstance(resources, dict) else ():
                if not isinstance(materials, list):
                    error(f"resource_table.{rarity}", "expected an array")
                    continue
                for i, item in enumerate(materials):
                    self.reference(
                        name,
                        entity,
                        f"resource_table.{rarity}[{i}]",
                        item,
                        "materials_catalog",
                        "material",
                    )
            exits = row.get("exits", {})
            if not isinstance(exits, dict):
                error("exits", "expected an object")
                continue
            for direction, route in exits.items():
                field = f"exits.{direction}"
                if not isinstance(route, dict):
                    error(field, "expected an exit object")
                    continue
                one_way = route.get("one_way", False)
                if type(one_way) is not bool:
                    error(f"{field}.one_way", "expected a boolean")
                dest = route.get("destination")
                if self.reference(name, entity, f"{field}.destination", dest, name, "destination"):
                    returns = locations[dest].get("exits", {})
                    if one_way is True:
                        notice(f"{field}.one_way", f"explicit one-way exit to {dest!r}")
                    elif not isinstance(returns, dict) or not any(
                        isinstance(edge, dict) and edge.get("destination") == entity for edge in returns.values()
                    ):
                        error(
                            f"{field}.destination",
                            f"exit to {dest!r} has no return exit",
                        )
                requires = route.get("requires", "")
                if not isinstance(requires, str):
                    error(f"{field}.requires", "expected a string")
                    continue
                for i, branch in enumerate(requires.split("||")):
                    if branch.strip().startswith("item:"):
                        self.reference(
                            name,
                            entity,
                            f"{field}.requires[{i}]",
                            branch.strip()[5:],
                            "items",
                            "item",
                        )

    def npcs(self) -> None:
        name = "npcs"
        for entity, row in self.entities(name).items():
            schedule = row.get("schedule")
            if not isinstance(schedule, dict):
                self.error(name, entity, "schedule", "expected an object")
            else:
                for slot, location in schedule.items():
                    self.reference(
                        name,
                        entity,
                        f"schedule.{slot}",
                        location,
                        "locations",
                        "location",
                    )
            voice = row.get("voice_id")
            if not isinstance(voice, str) or voice not in VOICES:
                self.error(name, entity, "voice_id", f"unregistered voice_id {voice!r}")
            knowledge = row.get("knowledge")
            tiers = {"free", "disposition >= friendly", "disposition >= trusted"}
            if not isinstance(knowledge, dict) or len(tiers.intersection(knowledge)) < 2:
                self.error(name, entity, "knowledge", "expected at least two knowledge tiers")
        for entity, row in self.entities("factions").items():
            if row.get("leader") is not None:
                self.reference("factions", entity, "leader", row["leader"], name, "NPC")

    def quests(self) -> None:
        name = "quests"
        for entity, row in self.entities(name).items():

            def object_at(value: object, field: str, entity: str = entity) -> dict:
                if isinstance(value, dict):
                    return value
                self.error(name, entity, field, "expected an object")
                return {}

            def array_at(value: object, field: str, entity: str = entity) -> list:
                if isinstance(value, list):
                    return value
                self.error(name, entity, field, "expected an array")
                return []

            self.reference(name, entity, "giver", row.get("giver"), "npcs", "giver NPC")
            for i, value in enumerate(array_at(row.get("scene_graph", []), "scene_graph")):
                field = f"scene_graph[{i}]"
                scene = object_at(value, field)
                if isinstance(value, dict):
                    self.reference(name, entity, f"{field}.scene_id", scene.get("scene_id"), "scenes", "scene")
            for i, value in enumerate(array_at(row.get("stages", []), "stages")):
                field = f"stages[{i}]"
                stage = object_at(value, field)
                if stage.get("target_location_id") is not None:
                    self.reference(
                        name,
                        entity,
                        f"{field}.target_location_id",
                        stage["target_location_id"],
                        "locations",
                        "location",
                    )
                condition = f"{field}.completion_conditions"
                cc = object_at(stage.get("completion_conditions", {}), condition)
                if "location" in cc:
                    self.reference(name, entity, f"{condition}.location", cc["location"], "locations", "location")
                if cc.get("encounter") is not None:
                    self.reference(
                        name,
                        entity,
                        f"{condition}.encounter",
                        cc["encounter"],
                        "encounter_templates",
                        "encounter",
                    )
                for j, item in enumerate(array_at(cc.get("items", []), f"{condition}.items")):
                    self.reference(name, entity, f"{condition}.items[{j}]", item, "items", "item")
                complete = object_at(stage.get("on_complete", {}), f"{field}.on_complete")
                rewards = f"{field}.on_complete.rewards"
                for j, value in enumerate(array_at(complete.get("rewards", []), rewards)):
                    reward = object_at(value, f"{rewards}[{j}]")
                    for key in ("item", "item_id"):
                        if key in reward:
                            self.reference(
                                name,
                                entity,
                                f"{rewards}[{j}].{key}",
                                reward[key],
                                "items",
                                "reward item",
                            )
                effects = f"{field}.on_complete.world_effects"
                self.effects(entity, effects, array_at(complete.get("world_effects", []), effects))
                for option, value in object_at(cc.get("options", {}), f"{condition}.options").items():
                    option_field = f"{condition}.options.{option}"
                    option_data = object_at(value, option_field)
                    effects = f"{option_field}.effects"
                    self.effects(entity, effects, array_at(option_data.get("effects", []), effects))

    def effects(self, entity: str, field: str, effects: list) -> None:
        npcs, companions = self.indexes["npcs"], self.indexes["companions"]
        for i, effect in enumerate(effects):
            if not isinstance(effect, str):
                self.error("quests", entity, f"{field}[{i}]", "expected a string")
                continue
            target = re.match(r"^(\w+)_disposition\s*[+-]\d+$", effect)
            if (
                target
                and npcs is not None
                and companions is not None
                and not is_valid_disposition_target(target[1], npcs.keys(), companions.keys())
            ):
                self.error("quests", entity, f"{field}[{i}]", f"unknown disposition target {target[1]!r}")

    def encounters(self) -> None:
        name = "encounter_templates"
        creatures = self.indexes["creatures"]
        npcs = self.indexes["npcs"]
        for entity, row in self.entities(name).items():
            reference_errors = encounter_reference_errors(row, creatures, npc_ids=npcs)
            for field, message in reference_errors:
                self.error(name, entity, field, message)
            if any(field == "definition" for field, _ in reference_errors):
                continue
            try:
                validate_scene(row)
            except ValueError as error:
                self.error(name, entity, "scene", str(error))

    def loot_and_gathering(self) -> None:
        loot_ids = self.indexes["loot_tables"]
        if loot_ids is not None:
            for entity, row in self.entities("creatures").items():
                for problem in validate_creature_stat_block(row, loot_ids=loot_ids):
                    field, _, message = problem.partition(": ")
                    self.error("creatures", entity, field, message)
        items, materials = self.indexes["items"], self.indexes["materials_catalog"]
        factions = self.indexes["factions"]
        for entity, row in self.entities("loot_tables").items():
            for field, problem in loot_table_errors(row, factions):
                self.error("loot_tables", entity, field, problem)
            if items is not None and materials is not None and isinstance(row.get("drops"), list):
                for i, drop in enumerate(row["drops"]):
                    item = drop.get("item_id") if isinstance(drop, dict) else None
                    owners = int(item in items) + int(item in materials) if isinstance(item, str) else 0
                    if owners != 1:
                        issue = "unknown" if owners == 0 else "ambiguous"
                        self.error(
                            "loot_tables",
                            entity,
                            f"drops[{i}].item_id",
                            f"{issue} drop {item!r}",
                        )
        for entity, row in self.entities("gathering_nodes").items():
            self.reference(
                "gathering_nodes",
                entity,
                "location_id",
                row.get("location_id"),
                "locations",
                "location_id",
            )
            self.reference(
                "gathering_nodes",
                entity,
                "resource_type",
                row.get("resource_type"),
                "materials_catalog",
                "resource_type",
            )


def validate_rows(rows: Snapshot, *, root: Path = ROOT, check_assets: bool = True) -> tuple[list[str], list[str]]:
    check = ReferenceCheck(rows)
    if check_assets:
        validate_audio(
            root,
            check.indexes["audio_manifest"],
            {name: check.entities(name) for name in AUDIO_CATALOGS if name != "audio_manifest"},
            check.error,
        )
    check.locations()
    check.npcs()
    check.quests()
    check.encounters()
    check.loot_and_gathering()
    return check.errors, check.notices


def check_tree(directory: Path, *, root: Path = ROOT) -> tuple[Snapshot, list[str], list[str]]:
    rows, load_errors = load_tree(directory)
    errors, notices = validate_rows(rows, root=root)
    return rows, [*load_errors, *errors], notices


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    root = parser.parse_args().root.resolve()
    _, errors, notices = check_tree(root / "content", root=root)
    for notice in notices:
        print(notice)
    for error in errors:
        print(error)
    print(f"Content check: {len(errors)} error(s), {len(notices)} notice(s)")
    return int(bool(errors))


if __name__ == "__main__":
    sys.exit(main())
