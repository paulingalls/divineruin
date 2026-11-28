import asyncio
import importlib
import json
from pathlib import Path

import pytest
from acceptance.merchant_harness import merchant_session
from acceptance.test_buy_from_merchant import result
from acceptance.test_merchant_restock import merchant_state
from acceptance.test_seed_atomic import ROOT, rows, seed_content
from acceptance.test_traveling_merchant import EXOTIC, FIRST_CART, STAR_CHART, TOWN, TRAVELER

import db
import traveling_merchant
from aethos_clock import aethos_dawn


@pytest.mark.parametrize("gate", ["python", "typescript"])
def test_invalid_itinerary_rolls_back(fresh_migrated_db, tmp_path, monkeypatch, capfd, gate):
    monkeypatch.setenv("DATABASE_URL", fresh_migrated_db)
    monkeypatch.setenv("SEED_PRODUCTION", "1")
    monkeypatch.setattr(seed_content, "CONTENT_DIR", tmp_path)
    for name in seed_content.TABLE_MAP:
        (tmp_path / name).write_bytes((ROOT / "content" / name).read_bytes())
    asyncio.run(seed_content.main())
    before = asyncio.run(rows(fresh_migrated_db))
    capfd.readouterr()

    validators = importlib.import_module("seed_catalogs")
    if gate == "python":

        async def accept_typescript(_snapshot: dict) -> None:
            return None

        monkeypatch.setattr(validators, "_validate_typescript", accept_typescript)
    else:
        monkeypatch.setattr(validators, "_validate_python", lambda _snapshot: None)
    path = tmp_path / "npcs.json"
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
        ("schedule", {"06:00-20:00": "unknown_settlement"}),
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
    for field, value, expected in [
        *itineraries,
        *(
            (field, {**route, **value} if field == "itinerary" and isinstance(value, dict) else value, "itinerary")
            for field, value in cases
        ),
    ]:
        invalid = {**traveler, field: value, "speech_style": "She whispers."}
        path.write_text(json.dumps([invalid if row is traveler else row for row in catalog]))
        refusal = None
        try:
            asyncio.run(seed_content.main())
        except ValueError as error:
            refusal = error
        assert asyncio.run(rows(fresh_migrated_db)) == before, (gate, field, value)
        diagnostics = f"{refusal}\n{capfd.readouterr().err}"
        assert any(
            TRAVELER in line and "itinerary" in line and expected in line for line in diagnostics.splitlines()
        ), diagnostics
        assert ("TypeScript runtime catalog validation failed" in str(refusal)) == (gate == "typescript")


async def test_reseed_preserves_depleted_exotic_cart(
    fresh_migrated_db: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DATABASE_URL", fresh_migrated_db)
    monkeypatch.setenv("SEED_PRODUCTION", "1")
    monkeypatch.setattr(traveling_merchant, "now", lambda: aethos_dawn(329))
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

            monkeypatch.setattr(seed_content, "CONTENT_DIR", tmp_path)
            for name in seed_content.TABLE_MAP:
                (tmp_path / name).write_bytes((ROOT / "content" / name).read_bytes())
            path = tmp_path / "npcs.json"
            catalog = json.loads(path.read_text())
            route = next(row["itinerary"] for row in catalog if row["id"] == TRAVELER)
            route["feature_rotation"].reverse()
            path.write_text(json.dumps(catalog))
            path = tmp_path / "inventory_pools.json"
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
