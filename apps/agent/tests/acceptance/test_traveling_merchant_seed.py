# proof-family: catalog-seeding
import asyncio
import json
from pathlib import Path

import asyncpg
import pytest
from acceptance._seed_snapshot import production_mode, rows
from acceptance.merchant_harness import merchant_session
from acceptance.test_buy_from_merchant import result
from acceptance.test_creature_catalog import seed_content
from acceptance.test_merchant_restock import merchant_state
from pack_files import scratch_pack

import db
from aethos_clock import aethos_dawn

# Pins the shipped cart, restock, and sale catalog upgrades.
pytestmark = pytest.mark.pack_acceptance

TRAVELER = "traveling_merchant"
TOWN = "millhaven"
EXOTIC = "rare_crafting_reagents"
STAR_CHART = "alindra_star_chart"
FIRST_CART = dict.fromkeys(
    (
        "healers_kit",
        "lantern_hooded",
        "tent_two",
        "grappling_hook",
        "holy_symbol",
        "ink_quill",
        "crystal_flask",
        EXOTIC,
        STAR_CHART,
    ),
    1,
)


def test_invalid_itinerary_rolls_back(fresh_migrated_db, tmp_path, monkeypatch, capfd):
    pack = scratch_pack(tmp_path, monkeypatch)
    monkeypatch.setenv("DATABASE_URL", fresh_migrated_db)
    production_mode(monkeypatch)
    asyncio.run(seed_content.main())
    before = asyncio.run(rows(fresh_migrated_db))
    capfd.readouterr()

    path = pack / "npcs.json"
    catalog = json.loads(path.read_text())
    traveler = next(row for row in catalog if row["id"] == TRAVELER)
    cases = [
        ("itinerary", None),
        ("itinerary", {"arrival_weekdays": [0, 3], "location": TOWN}),
        ("itinerary", {"arrival_weekdays": [0]}),
        ("itinerary", {"arrival_weekdays": [False, 3]}),
        ("itinerary", {"arrival_weekdays": [0.5, 3]}),
        ("itinerary", {"arrival_weekdays": ["0", 3]}),
        ("itinerary", {"arrival_weekdays": [-1, 3]}),
        ("itinerary", {"arrival_weekdays": [3, 0]}),
        ("itinerary", {"arrival_weekdays": [0, 2]}),
        ("itinerary", {"arrival_weekdays": [0, 5]}),
        ("itinerary", {"arrival_weekdays": [2, 6]}),
        ("schedule", {}),
        ("schedule", {"06:00-20:00": TOWN, "20:00-23:00": TOWN}),
        ("schedule", {"06:99-20:00": TOWN}),
        ("schedule", {"06:00-20:00\n": TOWN}),
        ("schedule", {"05:59-20:00": TOWN}),
        ("schedule", {"20:00-06:00": TOWN}),
        ("schedule", {"06:00-24:01": TOWN}),
        ("schedule", {"06:00-20:00": "greyvale_south_road"}),
        ("inventory_pool", "weapons_armor_basic"),
        ("role_archetype", "merchant_general_goods"),
    ]
    route = traveler["itinerary"]
    rotation = route["feature_rotation"]
    feature_cases = [
        ("missing_item", [{**rotation[0], "item_id": "missing_item"}, *rotation[1:]]),
        ("feature_rotation", rotation[:1]),
        (rotation[0]["item_id"], [*rotation, rotation[0]]),
        ("road_story", [{**rotation[0], "road_story": "  "}, *rotation[1:]]),
        ("road_story", [{**rotation[0], "road_story": "One line.\nAnother."}, *rotation[1:]]),
        *[
            (item_id, [{**rotation[0], "item_id": item_id}, *rotation[1:]])
            for item_id in ("rope_hemp", "lantern_hooded", EXOTIC)
        ],
    ]
    itineraries = [
        ("itinerary", {**route, "feature_rotation": entries}, diagnostic) for diagnostic, entries in feature_cases
    ]
    rumor = {
        "item_id": "ashmark_intelligence_report",
        "quest_id": "greyvale_anomaly",
        "stage_id": "stage_2_gather_intel",
        "hook": "I heard the watch bell from the road.",
    }
    for key, bad_id, diagnostic in (
        ("item_id", "missing_rumor_item", "unknown item 'missing_rumor_item'"),
        ("quest_id", "missing_rumor_quest", "unknown quest 'missing_rumor_quest'"),
        ("stage_id", "missing_rumor_stage", "unknown stage 'missing_rumor_stage'"),
        ("stage_id", "stage_1_assess_defenses", "unknown stage 'stage_1_assess_defenses'"),
        ("item_id", rotation[0]["item_id"], "overlaps shared cart stock"),
        ("item_id", "lantern_hooded", "overlaps shared cart stock"),
    ):
        invalid = {**rumor, key: bad_id}
        itineraries.append(("itinerary", {**route, "rumors": [invalid]}, diagnostic))
    itineraries.append(("itinerary", {**route, "rumors": [rumor, rumor]}, f"repeats item {rumor['item_id']!r}"))
    for field, value, expected in [
        *itineraries,
        *(
            (field, {**route, **value} if field == "itinerary" and isinstance(value, dict) else value, field)
            for field, value in cases
        ),
    ]:
        invalid = {**traveler, field: value, "speech_style": "She whispers."}
        path.write_text(json.dumps([invalid if row is traveler else row for row in catalog]))
        with pytest.raises(SystemExit) as refusal:
            asyncio.run(seed_content.main())
        assert refusal.value.code == 1
        assert asyncio.run(rows(fresh_migrated_db)) == before, (field, value)
        output = capfd.readouterr().out
        assert any(TRAVELER in line and expected in line for line in output.splitlines()), output

    path.write_text(json.dumps(catalog))
    clock_path = pack / "world_clock.json"
    clock = json.loads(clock_path.read_text())
    clock_path.write_text(json.dumps({**clock, "day_start_hour": 7}))
    with pytest.raises(SystemExit) as refusal:
        asyncio.run(seed_content.main())
    assert refusal.value.code == 1
    assert asyncio.run(rows(fresh_migrated_db)) == before
    assert any(TRAVELER in line and "from dawn" in line for line in capfd.readouterr().out.splitlines())


async def test_reseed_preserves_depleted_exotic_cart(
    fresh_migrated_db: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, set_aethos_clock
) -> None:
    pack = scratch_pack(tmp_path, monkeypatch)
    monkeypatch.setenv("DATABASE_URL", fresh_migrated_db)
    production_mode(monkeypatch)
    set_aethos_clock(aethos_dawn(329))
    await seed_content.main()
    try:
        async with merchant_session(location=TOWN, npc=TRAVELER, gold=100, held=0) as trade:
            feature = result(await trade.browse(TRAVELER))["feature_item"]
            quote = result(await trade.purchase(EXOTIC, TRAVELER, 1))
            assert result(await trade.purchase(EXOTIC, TRAVELER, 1, quote["offer_id"]))["status"] == "purchased"
            before = await merchant_state(TRAVELER)
            assert before["current_inventory"] == {**FIRST_CART, EXOTIC: 0}
            await seed_content.main()
            assert result(await trade.browse(TRAVELER, "Rare Crafting Reagents"))["in_stock"] is False
            assert result(await trade.browse(TRAVELER, feature["name"]))["feature_item"] == feature
            assert await merchant_state(TRAVELER) == before

            quote = result(await trade.purchase(STAR_CHART, TRAVELER, 1))
            result(await trade.purchase(STAR_CHART, TRAVELER, 1, quote["offer_id"]))
            depleted = await merchant_state(TRAVELER)
            assert depleted["current_inventory"][STAR_CHART] == 0

            path = pack / "npcs.json"
            catalog = json.loads(path.read_text())
            route = next(row["itinerary"] for row in catalog if row["id"] == TRAVELER)
            route["feature_rotation"].reverse()
            path.write_text(json.dumps(catalog))
            path = pack / "inventory_pools.json"
            pools = json.loads(path.read_text())
            general = next(row for row in pools if row["id"] == "general_supplies")
            general["tier_2_items"] = [row for row in general["tier_2_items"] if row["item_id"] != "lantern_hooded"]
            path.write_text(json.dumps(pools))
            del depleted["current_inventory"]["lantern_hooded"]
            await seed_content.main()
            assert result(await trade.browse(TRAVELER, feature["name"]))["feature_item"] == {
                **feature,
                "quantity": 0,
                "in_stock": False,
            }
            assert await merchant_state(TRAVELER) == depleted
    finally:
        await db.close_all()


@pytest.mark.parametrize(
    "file,entity,path,bad_value",
    [
        ("inventory_pools.json", "weapons_armor_basic", ("buys",), ["unknown_item_type"]),
        ("inventory_pools.json", "weapons_armor_basic", ("tier_2_items", 0, "item_id"), "missing_item"),
        ("role_archetypes.json", "blacksmith", ("inventory_pool",), "missing_pool"),
        ("npcs.json", "grimjaw_blacksmith", ("inventory_pool",), "missing_pool"),
        ("pricing.json", "economy", ("merchant_gold_sp",), "invalid"),
        ("pricing.json", "economy", ("stock_modifiers", "trade_hub", "tier_3_allowed"), "yes"),
        ("pricing.json", "economy", ("stock_modifiers", "military", "quantity_multiplier"), "missing_pool_key"),
    ],
)
def test_production_reseed_rejects_sale_catalog(
    fresh_migrated_db, tmp_path, monkeypatch, capfd, file, entity, path, bad_value
):
    pack = scratch_pack(tmp_path, monkeypatch)
    monkeypatch.setenv("DATABASE_URL", fresh_migrated_db)
    production_mode(monkeypatch)

    asyncio.run(seed_content.main())
    if path[0] == "tier_2_items":
        asyncio.run(install_legacy_pools(fresh_migrated_db))
    before = asyncio.run(rows(fresh_migrated_db))
    assert before["inventory_pools"] and before["npcs"]
    capfd.readouterr()

    content = pack / file
    catalog = json.loads(content.read_text())
    target = next(row for row in catalog if row["id"] == entity)
    *parents, field = path
    for key in parents:
        target = target[key]
    if bad_value == "missing_pool_key":
        del target[field]["black_market"]
    else:
        target[field] = bad_value
    content.write_text(json.dumps(catalog))
    content = pack / "pricing.json"
    pricing = json.loads(content.read_text())
    pricing[0]["repair_cost_sp"]["common"] += 1
    content.write_text(json.dumps(pricing))

    with pytest.raises(SystemExit) as refusal:
        asyncio.run(seed_content.main())
    assert refusal.value.code == 1
    diagnostics = capfd.readouterr().out
    assert any(entity in line and field in line for line in diagnostics.splitlines()), diagnostics
    assert asyncio.run(rows(fresh_migrated_db)) == before


POOL_FIXTURES = Path(__file__).resolve().parents[4] / "packages/shared/fixtures"


async def install_legacy_pools(dsn: str) -> None:
    legacy = json.loads((POOL_FIXTURES / "legacy-inventory-pools.json").read_text())
    conn = await asyncpg.connect(dsn)
    try:
        async with conn.transaction():
            await conn.execute("DELETE FROM inventory_pools")
            await conn.executemany(
                "INSERT INTO inventory_pools(id, data) VALUES ($1, $2::jsonb)",
                [(row["id"], json.dumps(row)) for row in legacy["pools"]],
            )
            for table, bindings in (("npcs", legacy["npc_bindings"]), ("role_archetypes", legacy["role_bindings"])):
                await conn.executemany(
                    f"UPDATE {table} SET data=jsonb_set(data, '{{inventory_pool}}', $2::jsonb) WHERE id=$1",
                    [(entity, json.dumps(binding)) for entity, binding in bindings.items()],
                )
    finally:
        await conn.close()


def test_production_reseed_upgrades_flat_inventory_pools(fresh_migrated_db, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", fresh_migrated_db)
    production_mode(monkeypatch)
    asyncio.run(seed_content.main())
    asyncio.run(install_legacy_pools(fresh_migrated_db))
    asyncio.run(seed_content.main())

    expected = json.loads((POOL_FIXTURES / "inventory-pool-cases.json").read_text())
    after = asyncio.run(rows(fresh_migrated_db))
    variant_ids = set(expected["masterwork_variants"].values())
    assert {row["id"]: row["data"].get("damage_bonus") for row in after["items"] if row["id"] in variant_ids} == {
        item_id: 1 for item_id in variant_ids
    }
    assert {row["id"]: row["data"] for row in after["inventory_pools"]} == {row["id"]: row for row in expected["pools"]}
    assert {row["id"]: row["data"]["inventory_pool"] for row in after["npcs"] if row["data"]["inventory_pool"]} == (
        expected["npc_bindings"]
    )
    assert {row["id"]: row["data"]["inventory_pool"] for row in after["role_archetypes"]} == expected["role_bindings"]
    asyncio.run(seed_content.main())
    assert asyncio.run(rows(fresh_migrated_db)) == after


async def test_retired_feature_is_refused_during_the_same_cart_visit(
    fresh_migrated_db: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, set_aethos_clock
) -> None:
    from acceptance.release_snapshot_fixtures import replace_row

    from session_versions import capture

    pack = scratch_pack(tmp_path, monkeypatch)
    monkeypatch.setenv("DATABASE_URL", fresh_migrated_db)
    production_mode(monkeypatch)
    set_aethos_clock(aethos_dawn(329))
    await seed_content.main()
    first = (await capture()).content_release_id
    try:
        async with merchant_session(location=TOWN, npc=TRAVELER, gold=100, held=0, own_merchant=False) as trade:
            feature = result(await trade.browse(TRAVELER))["feature_item"]
            assert feature["item_id"] == STAR_CHART
            quote = result(await trade.purchase(STAR_CHART, TRAVELER, 1))

            path = pack / "npcs.json"
            rows = json.loads(path.read_text())
            rotation = next(row for row in rows if row["id"] == TRAVELER)["itinerary"]["feature_rotation"]
            rotation[:] = [entry for entry in rotation if entry["item_id"] != STAR_CHART]
            path.write_text(json.dumps(rows))
            path = pack / "inventory_pools.json"
            pools = json.loads(path.read_text())
            for pool in pools:
                pool["tier_3_items"] = [entry for entry in pool["tier_3_items"] if entry["item_id"] != STAR_CHART]
            path.write_text(json.dumps(pools))
            replace_row(pack, "items", STAR_CHART, retired={})
            await seed_content.main()
            assert result(await trade.browse(TRAVELER))["feature_item"] == feature

        await db.close_all()
        assert (await capture()).content_release_id != first
        async with merchant_session(location=TOWN, npc=TRAVELER, gold=100, held=0, own_merchant=False) as newcomer:
            assert "feature_item" not in result(await newcomer.browse(TRAVELER))
            refusal = result(await newcomer.purchase(STAR_CHART, TRAVELER, 1, quote["offer_id"]))
            assert (refusal["status"], refusal["reason"]) == ("refused", "retired_item")
            state = await merchant_state(TRAVELER)
            assert state["current_inventory"][STAR_CHART] == 1

        path = pack / "items.json"
        path.write_text(json.dumps([row for row in json.loads(path.read_text()) if row["id"] != STAR_CHART]))
        await seed_content.main()
        await db.close_all()
        await capture()
        async with merchant_session(location=TOWN, npc=TRAVELER, gold=100, held=0, own_merchant=False) as fresh:
            assert result(await fresh.browse(TRAVELER))["feature_item"]["item_id"] != STAR_CHART
            assert STAR_CHART not in (await merchant_state(TRAVELER))["current_inventory"]
    finally:
        await db.close_all()
