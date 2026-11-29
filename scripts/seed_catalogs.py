"""Validate transactional rows with the same parsers used at process startup."""

import asyncio
import importlib
import json
from pathlib import Path

PYTHON_CATALOGS = (
    ("items", "weapon_proficiency", "validate_weapon_profile"),
    ("archetypes", "archetypes", "parse_archetype_row"),
    ("racial_resonance_bonuses", "racial_resonance", "parse_racial_resonance_row"),
    ("archetype_abilities", "abilities", "parse_ability_row"),
    ("archetype_milestones", "milestones", "parse_milestone_row"),
    ("mentor_variants", "mentor_variants", "parse_mentor_variant_row"),
    ("role_archetypes", "role_archetypes", "parse_role_archetype_row"),
    ("settlement_templates", "settlement_templates", "parse_settlement_template_row"),
    ("npcs", "npcs", "parse_npc_row"),
    ("companions", "companion_profiles", "parse_companion_row"),
    ("training_activity_types", "training_rules", "parse_activity_type_row"),
    (
        "hollowed_hallucinations",
        "hollowed_hallucinations",
        "parse_hollowed_hallucination_row",
    ),
)
SERVER_TABLES = (
    "locations",
    "spells",
    "creatures",
    "training_activity_types",
    "training_programs",
    "errand_templates",
    "recipes",
    "items",
    "quests",
    "archetypes",
    "archetype_abilities",
    "mentor_variants",
    "role_archetypes",
    "archetype_milestones",
    "pricing",
    "inventory_pools",
)


async def validate_runtime_catalogs(conn) -> None:
    tables = set(SERVER_TABLES) | {row[0] for row in PYTHON_CATALOGS}
    snapshot = {}
    for table in sorted(tables):
        rows = await conn.fetch(f"SELECT id, data FROM {table}")
        if not rows:
            raise ValueError(f"{table} produced no rows")
        snapshot[table] = [{"id": row["id"], "data": json.loads(row["data"])} for row in rows]
    await _validate_typescript(snapshot)
    _validate_python(snapshot)


def _validate_python(snapshot: dict) -> None:
    from catalog_parse import parse_dict, parse_str, parse_str_list
    from economy_pricing import parse_economy_pricing
    from inventory_pools import bound_inventory_pools, parse_inventory_pools
    from role_archetypes import validate_role_pool_binding
    from sale_pricing import economy_size, merchant_gold_allocation
    from traveling_merchant import EXOTIC_POOL, parse_itinerary

    pools = parse_inventory_pools(snapshot["inventory_pools"], snapshot["items"])
    economy = next((row["data"] for row in snapshot["pricing"] if row["id"] == "economy"), None)
    if economy is None:
        raise ValueError("pricing: no 'economy' row")
    pricing = parse_economy_pricing(economy)
    if pricing["stock_modifiers"]["military"]["quantity_multiplier"].keys() != pools.keys():
        raise ValueError(
            "pricing[economy].stock_modifiers.military.quantity_multiplier must match the inventory pool ids"
        )
    locations = {row["id"]: row["data"] for row in snapshot["locations"]}
    item_ids = {row["id"] for row in snapshot["items"]}
    quest_stages = {}
    for quest in snapshot["quests"]:
        quest_id = quest["id"]
        data = quest["data"]
        stages = {stage["id"] for stage in data["stages"]}
        quest_stages[quest_id] = stages
        field = f"quests[{quest_id}].global_hints"
        hints = parse_dict(data.get("global_hints"), field)
        for stage_id, value in hints.items():
            if stage_id not in stages:
                raise ValueError(f"{field} references unknown stage '{stage_id}'")
            entry = f"{field}.{stage_id}"
            lines = parse_str_list(value, entry)
            if len(lines) != 3:
                raise ValueError(f"{entry} must contain exactly three hints")
            for index, line in enumerate(lines):
                if not line.strip():
                    raise ValueError(f"{entry}[{index}] must not be blank")
        for stage_id in stages:
            if stage_id not in hints:
                raise ValueError(f"{field} is missing stage '{stage_id}'")
    for npc in snapshot["npcs"]:
        if itinerary := parse_itinerary(npc["id"], npc["data"]):
            ctx = f"npcs[{npc['id']}].itinerary schedule location {itinerary.location_id!r}"
            location = parse_dict(locations.get(itinerary.location_id), ctx)
            economy_size(location.get("settlement_tier"), ctx)
            general = pools["general_supplies"]
            ordinary_stock = {
                *general["tier_1_items"],
                *(entry["item_id"] for entry in general["tier_2_items"]),
                *(entry["item_id"] for entry in pools[EXOTIC_POOL]["tier_2_items"]),
            }
            field = f"npcs[{npc['id']}].itinerary.feature_rotation"
            for feature in itinerary.feature_rotation:
                item_id = feature["item_id"]
                if item_id not in item_ids:
                    raise ValueError(f"{field} references unknown item {item_id!r}")
                if item_id in ordinary_stock:
                    raise ValueError(f"{field} item {item_id!r} overlaps ordinary cart stock")
            cart_stock = ordinary_stock | {feature["item_id"] for feature in itinerary.feature_rotation}
            for rumor in itinerary.rumors:
                item_id, quest_id, stage_id = (
                    rumor["item_id"],
                    rumor["quest_id"],
                    rumor["stage_id"],
                )
                field = f"npcs[{npc['id']}].itinerary.rumors"
                if item_id not in item_ids:
                    raise ValueError(f"{field} references unknown item {item_id!r}")
                if item_id in cart_stock:
                    raise ValueError(f"{field} item {item_id!r} overlaps shared cart stock")
                if quest_id not in quest_stages:
                    raise ValueError(f"{field} references unknown quest {quest_id!r}")
                if stage_id not in quest_stages[quest_id]:
                    raise ValueError(f"{field} references unknown stage {stage_id!r} in quest {quest_id!r}")
    merchant_pools = bound_inventory_pools(snapshot["npcs"], pools)
    for npc in snapshot["npcs"]:
        if binding := npc["data"]["inventory_pool"]:
            pool = merchant_pools[binding]
            ctx = f"npcs[{npc['id']}].schedule"
            schedule = parse_dict(npc["data"].get("schedule"), ctx)
            for location_id in {parse_str(value, ctx) for value in schedule.values()}:
                merchant_gold_allocation(pool, locations.get(location_id), pricing, location_id=location_id)
    spells = importlib.import_module("spells")
    creatures = [{"id": row["id"], "category": row["data"]["category"]} for row in snapshot["creatures"]]
    spells.set_spells(spells.parse_spell_catalog(snapshot["spells"], creatures))
    for table, name, parser in PYTHON_CATALOGS:
        module = importlib.import_module(name)
        for row in snapshot[table]:
            parsed = getattr(module, parser)(row["id"], row["data"])
            if table == "role_archetypes":
                validate_role_pool_binding(parsed, pools)


async def _validate_typescript(snapshot: dict) -> None:
    command = Path(__file__).with_name("seed_catalogs.ts")
    process = await asyncio.create_subprocess_exec(
        "bun", "--no-env-file", "run", str(command), stdin=asyncio.subprocess.PIPE
    )
    await process.communicate(json.dumps(snapshot).encode())
    if process.returncode:
        raise ValueError("TypeScript runtime catalog validation failed")


async def invalidate_content_cache() -> None:
    command = Path(__file__).with_name("seed_cache.ts")
    process = await asyncio.create_subprocess_exec("bun", "--no-env-file", "run", str(command))
    try:
        async with asyncio.timeout(15):
            await process.wait()
        if process.returncode:
            raise RuntimeError("Valkey content-cache invalidation failed")
    except TimeoutError:
        raise RuntimeError("Valkey content-cache invalidation timed out") from None
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
