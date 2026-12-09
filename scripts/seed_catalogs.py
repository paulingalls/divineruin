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
    "npcs",
    "spells",
    "creatures",
    "training_activity_types",
    "training_programs",
    "errand_templates",
    "recipes",
    "items",
    "archetypes",
    "god_agent_state",
    "engine_implementations",
    "archetype_abilities",
    "mentor_variants",
    "role_archetypes",
    "archetype_milestones",
    "pricing",
    "inventory_pools",
)


async def validate_runtime_catalogs(conn, pk_columns: dict[str, str]) -> None:
    tables = set(SERVER_TABLES) | {row[0] for row in PYTHON_CATALOGS} | {"regions", "cultures"}
    snapshot = {}
    for table in sorted(tables):
        rows = await conn.fetch(f"SELECT {pk_columns.get(table, 'id')} AS id, data FROM {table}")
        if not rows:
            raise ValueError(f"{table} produced no rows")
        snapshot[table] = [{"id": row["id"], "data": json.loads(row["data"])} for row in rows]
    await _validate_typescript({table: snapshot[table] for table in SERVER_TABLES})
    _validate_python(snapshot)


def _validate_python(snapshot: dict) -> None:
    from economy_pricing import parse_economy_pricing
    from inventory_pools import bound_inventory_pools, parse_inventory_pools
    from role_archetypes import validate_role_pool_binding
    from sale_pricing import merchant_gold_allocation
    from world_cultures import catalog as cultures
    from world_regions import catalog as regions

    for catalog in (regions, cultures):
        for row in snapshot[catalog.table]:
            catalog.parse(row["id"], row["data"])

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
    merchant_pools = bound_inventory_pools(snapshot["npcs"], pools)
    for npc in snapshot["npcs"]:
        if binding := npc["data"]["inventory_pool"]:
            pool = merchant_pools[binding]
            for location_id in set(npc["data"]["schedule"].values()):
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
