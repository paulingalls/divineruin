"""Resolve cross-references in authored world content."""

from collections.abc import Callable

from inventory_pools import parse_inventory_pools
from npc_schedule import parse_schedule
from sale_pricing import economy_size
from traveling_merchant import EXOTIC_POOL, itinerary_from_validated_npc
from voices import admit_voices
from world_schema import ContentSchemaError


def admit_reference(
    indexes: dict,
    report: Callable[[str, str, str, str], None],
    kind: str,
    entity: str,
    field: str,
    value: str,
    target: str,
    label: str,
) -> bool:
    index = indexes[target]
    if index is None:
        return False
    if value not in index:
        report(kind, entity, field, f"unknown {label} {value!r}")
        return False
    return True


def itinerary_errors(
    entity: str,
    npc: dict,
    locations: dict | None,
    items: dict | None,
    quests: dict | None,
    pool_rows: object,
    *,
    day_start_hour: int,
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

    for feature in itinerary.feature_rotation:
        item_id = feature["item_id"]
        if items is not None and item_id not in items:
            errors.append(("itinerary.feature_rotation", f"references unknown item {item_id!r}"))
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
        if items is not None and item_id not in items:
            errors.append((field, f"references unknown item {item_id!r}"))
        if item_id in cart_stock:
            errors.append((field, f"item {item_id!r} overlaps shared cart stock"))
        if quests is not None:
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
