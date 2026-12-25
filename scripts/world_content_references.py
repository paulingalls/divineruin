"""Resolve cross-references in authored world content."""

from collections.abc import Callable
from dataclasses import dataclass

from content_retirement import is_retired
from event_rows import active
from exit_policy import requirement_leaves
from inventory_pools import parse_inventory_pools
from npc_schedule import parse_schedule
from player_flag_effect import ENGINE_TRUE_FLAGS
from sale_pricing import economy_size
from scene_encounter_registry import admit_scene_encounters
from starter_zone import STARTER_ZONE_TAG
from traveling_merchant import EXOTIC_POOL, itinerary_from_validated_npc
from voices import admit_voices
from world_schema import ContentSchemaError

RETIRABLE_CATALOGS = frozenset({"items", "spells", "recipes", "quests", "npcs", "locations", "events"})


@dataclass(frozen=True)
class RequiredRow:
    source: tuple[str, str]
    target: tuple[str, str]
    return_exit: bool = False


def record_requirement(
    requirements: list[RequiredRow] | None,
    source: tuple[str, str],
    target: tuple[str, str],
    *,
    return_exit: bool = False,
) -> None:
    if requirements is not None:
        requirements.append(RequiredRow(source, target, return_exit))


def admit_reference(
    indexes: dict,
    report: Callable[[str, str, str, str], None],
    kind: str,
    entity: str,
    field: str,
    value: str,
    target: str,
    label: str,
    *,
    requirements: list[RequiredRow] | None = None,
    allow_retired: bool = False,
) -> bool:
    index = indexes[target]
    if index is None:
        return False
    if value not in index:
        report(kind, entity, field, f"unknown {label} {value!r}")
        return False
    source_retired = kind in RETIRABLE_CATALOGS and is_retired((indexes[kind] or {}).get(entity, {}))
    if (
        not allow_retired
        and target in RETIRABLE_CATALOGS
        and is_retired(index[value])
        and (
            not source_retired
            or field == "retired.successor"
            or (kind == "quests" and not (target == "items" and label == "reward item"))
            or (kind == "spells" and field == "creates_item.item_id")
        )
    ):
        record_requirement(requirements, (kind, entity), (target, value))
        report(kind, entity, field, f"retired {label} {value!r}")
        return False
    return True


def check_loot_drops(
    indexes: dict,
    report: Callable[[str, str, str, str], None],
    requirements: list[RequiredRow] | None = None,
) -> None:
    items, materials = indexes["items"], indexes["materials_catalog"]
    if items is None or materials is None:
        return
    for entity, row in (indexes["loot_tables"] or {}).items():
        for i, drop in enumerate(row["drops"]):
            item, field = drop["item_id"], f"drops[{i}].item_id"
            owners = int(item in items) + int(item in materials)
            if owners != 1:
                issue = "unknown" if owners == 0 else "ambiguous"
                report("loot_tables", entity, field, f"{issue} drop {item!r}")
            elif item in items:
                admit_reference(
                    indexes, report, "loot_tables", entity, field, item, "items", "item", requirements=requirements
                )


def check_retirement_references(
    indexes: dict,
    report: Callable[[str, str, str, str], None],
    *,
    scene_manifest: object,
    requirements: list[RequiredRow] | None = None,
) -> None:
    def entities(kind: str) -> dict:
        return indexes[kind] or {}

    def reference(kind: str, identity: str, field: str, target: str, value: str) -> None:
        admit_reference(
            indexes, report, kind, identity, field, value, target, f"{target} reference", requirements=requirements
        )

    for kind, field, target in (
        ("mentor_variants", "mentor_id", "npcs"),
        ("archetype_abilities", "spell_id", "spells"),
    ):
        for identity, row in entities(kind).items():
            if value := row.get(field):
                reference(kind, identity, field, target, value)

    for kind, field in (("errand_templates", "valid_destinations"), ("gods", "temple_locations")):
        for identity, row in entities(kind).items():
            for value in row.get(field, []):
                reference(kind, identity, field, "locations", value)

    for identity, row in entities("factions").items():
        for value in row["territory"]:
            if value in entities("locations"):
                reference("factions", identity, "territory", "locations", value)

    for identity, row in entities("scenes").items():
        if location := row.get("entry_conditions", {}).get("location"):
            reference("scenes", identity, "entry_conditions.location", "locations", location)

    for identity, row in entities("npcs").items():
        if trigger := row["knowledge"].get("quest_triggered"):
            # This lore requires quest progress and cannot start the quest.
            admit_reference(
                indexes,
                report,
                "npcs",
                identity,
                "knowledge.quest_triggered.quest",
                trigger["quest"],
                "quests",
                "quests reference",
                allow_retired=True,
            )

    for identity, row in entities("encounter_templates").items():
        if (witness := row.get("witness")) in entities("npcs"):
            reference("encounter_templates", identity, "witness", "npcs", witness)

    for identity, row in entities("locations").items():
        for hidden in row.get("hidden_elements", []):
            if hidden["id"] in entities("items"):
                reference("locations", identity, "hidden_elements.id", "items", hidden["id"])

    for identity, row in entities("inventory_pools").items():
        for field in ("tier_1_items", "tier_2_items", "tier_3_items"):
            for entry in row[field]:
                item_id = entry if field == "tier_1_items" else entry["item_id"]
                reference("inventory_pools", identity, field, "items", item_id)

    for identity, row in entities("spells").items():
        if creation := row.get("creates_item"):
            reference("spells", identity, "creates_item.item_id", "items", creation["item_id"])

    for identity, row in entities("quests").items():
        for index, stage in enumerate(row["stages"]):
            for source in stage["completion_conditions"].get("sources", []):
                if source in entities("npcs"):
                    reference("quests", identity, f"stages[{index}].completion_conditions.sources", "npcs", source)

    for identity, row in entities("recipes").items():
        for source in row["discovery_sources"]:
            if source in entities("npcs"):
                reference("recipes", identity, "discovery_sources", "npcs", source)

    if indexes["locations"] is not None and not any(
        STARTER_ZONE_TAG in row["tags"] and not is_retired(row) for row in entities("locations").values()
    ):
        report("locations", "<file>", "tags", f"no live {STARTER_ZONE_TAG!r} location")

    if indexes["spells"] is not None:
        live_tiers = {(row["source"], row["spell_tier"]) for row in entities("spells").values() if not is_retired(row)}
        for identity, row in entities("archetypes").items():
            source = row.get("magic_source")
            if source in ("arcane", "divine", "primal"):
                for tier in row["starting_spell_tiers"]:
                    if (source, tier) not in live_tiers:
                        report("archetypes", identity, "starting_spell_tiers", f"no live {source} {tier} spell")

    if scene_manifest is not None:
        try:
            registrations = admit_scene_encounters(scene_manifest)
        except ContentSchemaError as error:
            report("scene_encounters", "scene_encounters", "/", str(error))
        else:
            for registration in registrations.values():
                for kind, ids in registration.content_ids.items():
                    for identity in ids:
                        reference("scene_encounters", registration.key, kind, kind, identity)


def itinerary_errors(
    entity: str,
    npc: dict,
    locations: dict | None,
    items: dict | None,
    quests: dict | None,
    pool_rows: object,
    *,
    day_start_hour: int,
    requirements: list[RequiredRow] | None = None,
) -> list[tuple[str, str]]:
    try:
        itinerary = itinerary_from_validated_npc(
            entity,
            npc,
            day_start_hour=day_start_hour,
            schedule=parse_schedule(npc["schedule"]),
        )
    except ValueError as error:
        return [("itinerary", str(error))]
    errors = []
    if locations is not None and itinerary.location_id in locations:
        location = locations[itinerary.location_id]
        try:
            economy_size(
                location.get("settlement_tier"),
                f"schedule location {itinerary.location_id!r}",
            )
        except ValueError as error:
            errors.append(("itinerary.schedule", str(error)))

    ordinary_stock = set()
    if items is not None:
        try:
            if not isinstance(pool_rows, list):
                raise ValueError("inventory_pools.json: expected a nonempty corpus")
            pools = parse_inventory_pools(
                [
                    {"id": row["id"], "data": row}
                    for row in pool_rows
                    if isinstance(row, dict) and row.get("id") in ("general_supplies", EXOTIC_POOL)
                ],
                [{"id": item_id, "data": data} for item_id, data in items.items()],
            )
            general = pools["general_supplies"]
            ordinary_stock = {
                *general["tier_1_items"],
                *(entry["item_id"] for entry in general["tier_2_items"]),
                *(entry["item_id"] for entry in pools[EXOTIC_POOL]["tier_2_items"]),
            }
        except (KeyError, TypeError, ValueError) as error:
            errors.append(("itinerary", f"invalid inventory pools: {error}"))

    def check_item(field: str, item_id: str) -> None:
        if items is not None and item_id not in items:
            errors.append((field, f"references unknown item {item_id!r}"))
        elif items is not None and not is_retired(npc) and is_retired(items[item_id]):
            record_requirement(requirements, ("npcs", entity), ("items", item_id))
            errors.append((field, f"references retired item {item_id!r}"))

    for feature in itinerary.feature_rotation:
        item_id = feature["item_id"]
        check_item("itinerary.feature_rotation", item_id)
        if item_id in ordinary_stock:
            errors.append(
                (
                    "itinerary.feature_rotation",
                    f"item {item_id!r} overlaps ordinary cart stock",
                )
            )
    cart_stock = ordinary_stock | {feature["item_id"] for feature in itinerary.feature_rotation}
    for rumor in itinerary.rumors:
        item_id, quest_id, stage_id = (
            rumor["item_id"],
            rumor["quest_id"],
            rumor["stage_id"],
        )
        field = "itinerary.rumors"
        check_item(field, item_id)
        if item_id in cart_stock:
            errors.append((field, f"item {item_id!r} overlaps shared cart stock"))
        if quests is not None:
            # A rumor reaches only players already on its quest, so the quest may be retired.
            if quest_id not in quests:
                errors.append((field, f"references unknown quest {quest_id!r}"))
            elif not any(stage["id"] == stage_id for stage in quests[quest_id]["stages"]):
                errors.append(
                    (
                        field,
                        f"references unknown stage {stage_id!r} in quest {quest_id!r}",
                    )
                )
    return errors


def voice_reference_errors(indexes: dict[str, dict[str, dict] | None]) -> list[str]:
    if indexes["voice_registry"] is None:
        return []
    try:
        admit_voices({kind: rows or {} for kind, rows in indexes.items()})
    except ContentSchemaError as error:
        return [str(error)]
    return []


def _true_player_flags(indexes: dict, quest_flags: set[str]) -> set[str]:
    flags = set(ENGINE_TRUE_FLAGS) | quest_flags
    flags.update(
        f"{element['id']}.discovered"
        for location in (indexes["locations"] or {}).values()
        if not is_retired(location)
        for element in location.get("hidden_elements", [])
    )
    flags.update(
        row["grant"]["flag"]
        for row in (indexes["archetype_milestones"] or {}).values()
        if row.get("grant") and row["grant"].get("flag")
    )
    return flags


def check_world_gates(
    indexes: dict,
    report: Callable[[str, str, str, str], None],
    requirements: list[RequiredRow] | None,
    quest_flags: set[str],
    world_flags: set[str],
) -> None:
    player_flags = _true_player_flags(indexes, quest_flags)

    def reference(source: str, identity: str, path: str, value: str, catalog: str, label: str) -> bool:
        return admit_reference(
            indexes,
            report,
            source,
            identity,
            path,
            value,
            catalog,
            label,
            requirements=requirements,
        )

    gates = []
    for identity, row in (indexes["locations"] or {}).items():
        if "requires" in row:
            gates.append(("locations", identity, "/requires", row["requires"]))
        gates.extend(
            ("locations", identity, f"/exits/{direction}/requires", edge["requires"])
            for direction, edge in row["exits"].items()
            if "requires" in edge
        )
    gates.extend(
        ("quests", identity, "/prerequisite", row["prerequisite"])
        for identity, row in (indexes["quests"] or {}).items()
        if "prerequisite" in row
    )
    gates.extend(
        ("events", identity, "/trigger/condition", trigger["condition"])
        for identity, row in (indexes["events"] or {}).items()
        if active(row) and isinstance(trigger := row["trigger"], dict) and "condition" in trigger
    )
    gates.extend(
        ("scenes", identity, "/offer/condition", row["offer"]["condition"])
        for identity, row in (indexes["scenes"] or {}).items()
        if "offer" in row and not is_retired(row)
    )
    for source, identity, prefix, requirement in gates:
        for path, kind, value in requirement_leaves(requirement, prefix):
            match kind:
                case "item":
                    reference(source, identity, path, value, "items", "item")
                case "quest_completed":
                    reference(source, identity, path, value, "quests", "quest")
                case "quest_stage_exact" if source != "events":
                    report(source, identity, path, "quest_stage_exact requires an event condition")
                case "quest_stage" | "quest_stage_exact":
                    quest, stage = value["quest"], value["stage"]
                    if reference(source, identity, f"{path}/quest", quest, "quests", "quest") and not any(
                        row["id"] == stage for row in indexes["quests"][quest]["stages"]
                    ):
                        report(
                            source,
                            identity,
                            f"{path}/stage",
                            f"unknown stage {stage!r} in quest {quest!r}",
                        )
                case "faction_tier":
                    faction, tier = value["faction"], value["tier"]
                    if reference(
                        source,
                        identity,
                        f"{path}/faction",
                        faction,
                        "factions",
                        "faction",
                    ) and (tier not in indexes["factions"][faction]["reputation_tiers"]):
                        report(
                            source,
                            identity,
                            f"{path}/tier",
                            f"unknown tier {tier!r} in faction {faction!r}",
                        )
                case "player_flag" if value not in player_flags:
                    report(
                        source,
                        identity,
                        path,
                        f"no producer for player flag {value!r}",
                    )
                case "world_flag" if value not in world_flags:
                    report(source, identity, path, f"no producer for world_flag {value!r}")
                case "beat":
                    report(
                        source,
                        identity,
                        path,
                        f"no producer for {kind} {value!r}",
                    )
                case "level_at_least" | "player_flag" | "world_flag":
                    pass
                case _:
                    raise ValueError(f"{source}: {identity}: {path}: unhandled requirement kind {kind!r}")
