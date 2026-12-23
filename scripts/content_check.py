"""Collect authored content reference failures without connecting to a database."""

# The standalone checker resolves agent modules from the repository root.
import json
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any

from content_audio import AUDIO_CATALOGS, check_ambience, validate_audio
from game_pack import ROOT, game_pack_dir

sys.path.insert(0, str(ROOT / "apps" / "agent"))

from content_agent_catalogs import (
    catalog_references,
    check_catalog_parsers,
    check_economy_catalogs,
    check_encounter_templates,
)
from content_world_rows import WORLD_SCHEMAS, world_indexes
from loot_validation import loot_table_errors
from world_content_references import (
    admit_reference,
    check_retirement_references,
    itinerary_errors,
    voice_reference_errors,
)

from aethos_clock import parse_world_clock
from content_retirement import is_retired
from creation_subset import admit_creation_offer
from creature_schema import validate_creature_stat_block
from encounter_family_content import CreatureRules
from npcs import admit_npcs
from terrain import region_type
from world_effect_targets import COMPANION_SHORTHAND, disposition_aliases
from world_schema import ContentSchemaError

Snapshot = dict[str, Any]
EntityIndex = dict[str, dict[str, Any]]


def reject_json_constant(token: str) -> None:
    raise ValueError(f"{token} is not a JSON number")


def load_tree(directory: Path) -> tuple[Snapshot, list[str]]:
    rows: Snapshot = {}
    errors: list[str] = []
    for path in sorted(directory.glob("*.json")):
        try:
            rows[path.name] = json.loads(path.read_text(), parse_constant=reject_json_constant)
        except (OSError, ValueError) as error:
            errors.append(f"{path.name}: <file>: data: {error}")
    return rows, errors


class ReferenceCheck:
    def __init__(self, rows: Snapshot) -> None:
        self.errors: list[str] = []
        self.notices: list[str] = []
        self.indexes = world_indexes(rows, self.errors)
        self.aliases: dict[str, str] = {}

    def error(self, name: str, entity: str, field: str, message: str) -> None:
        self.errors.append(f"{name}.json: {entity}: {field}: {message}")

    def entities(self, name: str) -> EntityIndex:
        return self.indexes[name] or {}

    def reference(self, name: str, entity: str, field: str, value: str, target: str, label: str) -> bool:
        return admit_reference(self.indexes, self.error, name, entity, field, value, target, label)

    def errand_frames(self) -> None:
        templates = self.entities("errand_templates")
        for companion_id, companion in self.entities("companions").items():
            for errand_type, template in templates.items():
                if companion_id not in template["blocked_companions"] and errand_type not in companion["errand_frames"]:
                    self.error(
                        "companions",
                        companion_id,
                        f"/errand_frames/{errand_type}",
                        "missing frame for allowed errand",
                    )

    def locations(self) -> None:
        name = "locations"
        locations = self.entities(name)
        coordinates: dict[tuple[float, float], str] = {}
        for entity, row in locations.items():

            def error(field: str, message: str, entity: str = entity) -> None:
                self.error(name, entity, field, message)

            def notice(field: str, message: str, entity: str = entity) -> None:
                self.notices.append(f"{name}.json: {entity}: {field}: {message}")

            self.reference(name, entity, "region", row["region"], "regions", "region")
            if is_retired(row):
                self.reference(name, entity, "retired.successor", row["retired"]["successor"], name, "successor")
            position = row["map_position"]
            coordinates_key = (position["x"], position["y"])
            previous = coordinates.setdefault(coordinates_key, entity)
            if previous != entity:
                error("map_position", f"coordinates already used by {previous!r}")
            terrain = row["terrain"]
            try:
                owner = region_type(terrain)
            except ValueError as problem:
                error("terrain", str(problem))
            else:
                if row["region_type"] != owner:
                    error(
                        "region_type",
                        f"terrain {terrain!r} requires {owner!r}, got {row['region_type']!r}",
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
            for rarity, materials in row.get("resource_table", {}).items():
                for i, item in enumerate(materials):
                    self.reference(
                        name,
                        entity,
                        f"resource_table.{rarity}[{i}]",
                        item,
                        "materials_catalog",
                        "material",
                    )
            for direction, route in row["exits"].items():
                field = f"exits.{direction}"
                dest = route["destination"]
                if self.reference(name, entity, f"{field}.destination", dest, name, "destination"):
                    if route.get("one_way", False):
                        notice(f"{field}.one_way", f"explicit one-way exit to {dest!r}")
                    elif not is_retired(row) and not any(
                        edge["destination"] == entity for edge in locations[dest]["exits"].values()
                    ):
                        error(
                            f"{field}.destination",
                            f"exit to {dest!r} has no return exit",
                        )
                requires = route.get("requires", "")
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

    def cultures(self) -> None:
        cultures = self.entities("cultures")
        categories = {row["category"] for row in self.entities("archetypes").values()}
        for entity, row in cultures.items():
            self.reference(
                "cultures",
                entity,
                "starting_location",
                row["starting_location"],
                "locations",
                "location",
            )
            for index, race in enumerate(row["races"]):
                self.reference(
                    "cultures",
                    entity,
                    f"races[{index}]",
                    race,
                    "racial_resonance_bonuses",
                    "race",
                )
            for index, category in enumerate(row["categories"]):
                if self.indexes["archetypes"] is not None and category not in categories:
                    self.error(
                        "cultures",
                        entity,
                        f"categories[{index}]",
                        f"unknown archetype category {category!r}",
                    )
            for index, deity in enumerate(row["deities"]):
                if deity != "none":
                    self.reference("cultures", entity, f"deities[{index}]", deity, "gods", "deity")

    def starting_kits(self) -> None:
        kits = {identity: row["starting_kit"] for identity, row in self.entities("archetypes").items()}
        items = self.entities("items")
        for identity, kit in kits.items():
            for slot, item_type in (
                ("main_hand", "weapon"),
                ("armor", "armor"),
                ("shield", "shield"),
            ):
                gear = kit[slot]
                if gear is None:
                    continue
                item_id = gear["item_id"]
                field = f"starting_kit.{slot}.item_id"
                if (
                    self.reference("archetypes", identity, field, item_id, "items", "item")
                    and items[item_id]["type"] != item_type
                ):
                    self.error(
                        "archetypes",
                        identity,
                        field,
                        f"{item_id!r} must be a {item_type}",
                    )

    def npcs(self) -> None:
        name = "npcs"
        try:
            clock = parse_world_clock(self.entities("world_clock").get("world_clock"))
        except ValueError:
            pass
        else:
            try:
                _, self.aliases = admit_npcs(
                    self.entities(name),
                    self.entities("companions"),
                    day_start_hour=clock.day_start_hour,
                )
            except ValueError as error:
                self.error(name, "<file>", "data", str(error))
                try:
                    self.aliases = disposition_aliases(self.entities(name), self.entities("companions"))
                except ValueError as alias_error:
                    if str(alias_error) != str(error):
                        self.error(name, "<file>", "data", str(alias_error))
        for entity, row in self.entities(name).items():
            for slot, location in row["schedule"].items():
                self.reference(name, entity, f"schedule.{slot}", location, "locations", "location")
        for entity, row in self.entities("factions").items():
            if row.get("leader") is not None:
                self.reference("factions", entity, "leader", row["leader"], name, "NPC")

    def quests(self) -> None:
        name = "quests"
        for entity, row in self.entities(name).items():
            self.reference(name, entity, "giver", row["giver"], "npcs", "giver NPC")
            for i, scene in enumerate(row.get("scene_graph", [])):
                self.reference(
                    name,
                    entity,
                    f"scene_graph[{i}].scene_id",
                    scene["scene_id"],
                    "scenes",
                    "scene",
                )
            stage_counts = Counter(stage["id"] for stage in row["stages"])
            for stage_id, count in stage_counts.items():
                if count > 1:
                    self.error(name, entity, "stages", f"duplicate stage id {stage_id!r}")
            stages = stage_counts.keys()
            hints = row["global_hints"].keys()
            for stage_id in sorted(hints - stages):
                self.error(
                    name,
                    entity,
                    "global_hints",
                    f"references unknown stage '{stage_id}'",
                )
            for stage_id in sorted(stages - hints):
                self.error(name, entity, "global_hints", f"is missing stage '{stage_id}'")
            for i, stage in enumerate(row["stages"]):
                field = f"stages[{i}]"
                if "target_location_id" in stage:
                    self.reference(
                        name,
                        entity,
                        f"{field}.target_location_id",
                        stage["target_location_id"],
                        "locations",
                        "location",
                    )
                condition = f"{field}.completion_conditions"
                cc = stage["completion_conditions"]
                if "location" in cc:
                    self.reference(
                        name,
                        entity,
                        f"{condition}.location",
                        cc["location"],
                        "locations",
                        "location",
                    )
                if "encounter" in cc:
                    self.reference(
                        name,
                        entity,
                        f"{condition}.encounter",
                        cc["encounter"],
                        "encounter_templates",
                        "encounter",
                    )
                for j, item in enumerate(cc.get("items", [])):
                    self.reference(name, entity, f"{condition}.items[{j}]", item, "items", "item")
                complete = stage["on_complete"]
                rewards = f"{field}.on_complete.rewards"
                for j, reward in enumerate(complete.get("rewards", [])):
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
                self.effects(
                    entity,
                    f"{field}.on_complete.world_effects",
                    complete.get("world_effects", []),
                )
                for option, value in cc.get("options", {}).items():
                    self.effects(
                        entity,
                        f"{condition}.options.{option}.effects",
                        value.get("effects", []),
                    )

    def itineraries(self) -> None:
        if not self.entities("world_clock"):
            return
        try:
            clock = parse_world_clock(self.entities("world_clock").get("world_clock"))
        except ValueError as error:
            self.error("world_clock", "<file>", "data", str(error))
            return
        pools = list(self.entities("inventory_pools").values())
        for entity, row in self.entities("npcs").items():
            if "itinerary" in row:
                for field, message in itinerary_errors(
                    entity,
                    row,
                    self.indexes["locations"],
                    self.indexes["items"],
                    self.indexes["quests"],
                    pools,
                    day_start_hour=clock.day_start_hour,
                ):
                    self.error("npcs", entity, field, message)

    def valid_disposition_target(self, target: str, npcs: EntityIndex, companions: EntityIndex) -> bool:
        if target == COMPANION_SHORTHAND:
            return bool(companions)
        return target in self.aliases or target in npcs or target in companions

    def effects(self, entity: str, field: str, effects: list) -> None:
        npcs, companions = self.indexes["npcs"], self.indexes["companions"]
        for i, effect in enumerate(effects):
            target = re.match(r"^(\w+)_disposition\s*[+-]\d+$", effect)
            if (
                target
                and npcs is not None
                and companions is not None
                and not self.valid_disposition_target(target[1], npcs, companions)
            ):
                self.error(
                    "quests",
                    entity,
                    f"{field}[{i}]",
                    f"unknown disposition target {target[1]!r}",
                )
            elif target and npcs is not None:
                npc_id = self.aliases.get(target[1], target[1])
                if npc_id in npcs:
                    self.reference("quests", entity, f"{field}[{i}]", npc_id, "npcs", "disposition target")

    def loot_and_gathering(self, family_rules: dict[str, CreatureRules]) -> None:
        loot_ids = self.indexes["loot_tables"]
        if loot_ids is not None:
            for entity, row in self.entities("creatures").items():
                for problem in validate_creature_stat_block(
                    row,
                    loot_ids=loot_ids,
                    regions_allowed=self.entities("regions").keys(),
                    family_rules=family_rules,
                ):
                    field, _, message = problem.partition(": ")
                    self.error("creatures", entity, field, message)
        items, materials = self.indexes["items"], self.indexes["materials_catalog"]
        factions = self.indexes["factions"]
        for entity, row in self.entities("loot_tables").items():
            for field, problem in loot_table_errors(row, factions):
                self.error("loot_tables", entity, field, problem)
            if items is not None and materials is not None:
                for i, drop in enumerate(row["drops"]):
                    item = drop["item_id"]
                    owners = int(item in items) + int(item in materials)
                    if owners != 1:
                        issue = "unknown" if owners == 0 else "ambiguous"
                        self.error(
                            "loot_tables",
                            entity,
                            f"drops[{i}].item_id",
                            f"{issue} drop {item!r}",
                        )
                    elif item in items:
                        self.reference("loot_tables", entity, f"drops[{i}].item_id", item, "items", "item")
        for entity, row in self.entities("gathering_nodes").items():
            if row["quantity"] > row["capacity"]:
                self.error("gathering_nodes", entity, "quantity", "exceeds capacity")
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


def validate_rows(
    rows: Snapshot,
    *,
    root: Path = ROOT,
    check_assets: bool = True,
    check_retirement: bool = True,
) -> tuple[list[str], list[str]]:
    check = ReferenceCheck(rows)
    if unbound := rows.keys() - WORLD_SCHEMAS.keys():
        check.errors.extend(f"unbound: {filename}" for filename in sorted(unbound))
        return check.errors, check.notices
    roster, races, classes, gods = (
        check.indexes[kind] for kind in ("creation_offer", "racial_resonance_bonuses", "archetypes", "gods")
    )
    if roster is not None and races is not None and classes is not None and gods is not None:
        try:
            admit_creation_offer(roster["creation_offer"], races, classes, gods)
        except ContentSchemaError as error:
            check.errors.append(str(error))
    named_owner_ids, family_rules = catalog_references(check.indexes, check.error)
    check_economy_catalogs(check.indexes, check.error)
    if check_retirement:
        registry = check.entities("scene_encounters").get("scene_encounters")
        check_retirement_references(check.indexes, check.error, scene_manifest=registry)
    check.errors.extend(voice_reference_errors(check.indexes))
    if check_assets:
        check_catalog_parsers(rows, check.indexes, root, check.error)
        validate_audio(
            root,
            check.indexes["audio_manifest"],
            {name: check.entities(name) for name in AUDIO_CATALOGS if name != "audio_manifest"},
            check.error,
        )
    check.locations()
    check.cultures()
    check.starting_kits()
    check.npcs()
    check.quests()
    check.itineraries()
    check.errand_frames()
    check_encounter_templates(check.indexes, named_owner_ids, check.error)
    check.loot_and_gathering(family_rules)
    return check.errors, check.notices


def check_tree(pack_dir: Path) -> tuple[Snapshot, list[str], list[str]]:
    rows, load_errors = load_tree(pack_dir / "content")
    if not rows:
        load_errors.append(f"{pack_dir / 'content'}: no usable pack files")
    errors, notices = validate_rows(rows)
    return rows, [*load_errors, *errors], notices


def main() -> int:
    _, errors, notices = check_tree(game_pack_dir())
    for notice in notices:
        print(notice)
    for error in errors:
        print(error)
    print(f"Content check: {len(errors)} error(s), {len(notices)} notice(s)")
    return int(bool(errors))


if __name__ == "__main__":
    sys.exit(main())
