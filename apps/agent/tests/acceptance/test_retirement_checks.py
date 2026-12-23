"""Exercise retirement admission through release checks and atomic seed."""

import json
from pathlib import Path

import pytest
from acceptance._seed_snapshot import release_history
from acceptance.release_snapshot_fixtures import apply, replace_row
from acceptance.release_snapshot_fixtures import authored_release as authored_release
from pack_files import scratch_pack


@pytest.mark.parametrize(
    ("catalog", "identity", "mark", "field"),
    [
        ("items", "ward_stone", True, "/retired"),
        ("recipes", "ward_stone", {"extra": True}, "/retired/extra"),
        ("locations", "fixture_fallow", {}, "/retired/successor"),
        ("locations", "fixture_fallow", {"successor": "missing_place"}, "retired.successor"),
        ("locations", "fixture_fallow", {"successor": "fixture_fallow"}, "retired.successor"),
    ],
)
def test_retirement_mark_is_checked(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    catalog: str,
    identity: str,
    mark: object,
    field: str,
) -> None:
    import content_check  # type: ignore[import-not-found]

    replace_row(scratch_pack(tmp_path, monkeypatch), catalog, identity, retired=mark)
    assert content_check.main() == 1
    assert f"{catalog}.json: {identity}: {field}:" in capsys.readouterr().out


async def test_retired_recipe_can_keep_its_output(authored_release: Path, fresh_migrated_db: str, capsys) -> None:
    pack = authored_release
    replace_row(pack, "items", "ward_stone", retired={})
    with pytest.raises(SystemExit) as refusal:
        await apply(fresh_migrated_db)
    assert refusal.value.code == 1
    assert "recipes.json: ward_stone: /output_item: retired items reference 'ward_stone'" in capsys.readouterr().out
    assert await release_history(fresh_migrated_db) == []

    replace_row(pack, "recipes", "ward_stone", retired={})
    await apply(fresh_migrated_db)


async def test_retired_location_needs_no_return_exit(authored_release: Path, fresh_migrated_db: str) -> None:
    content = authored_release
    path = content / "locations.json"
    rows = json.loads(path.read_text())
    for row in rows:
        row["exits"] = {
            direction: route for direction, route in row["exits"].items() if route["destination"] != "fixture_fallow"
        }
    path.write_text(json.dumps(rows))
    replace_row(content, "locations", "fixture_fallow", retired={"successor": "fixture_road"})
    await apply(fresh_migrated_db)


@pytest.mark.parametrize("edge", ["loot", "pool", "hidden", "creation"])
def test_item_references_cannot_restore_acquisition(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], edge: str
) -> None:
    import content_check  # type: ignore[import-not-found]

    pack = scratch_pack(tmp_path, monkeypatch)
    item = "ward_stone"
    replace_row(pack, "items", item, retired={})
    replace_row(pack, "recipes", item, retired={})
    if edge == "loot":
        replace_row(pack, "loot_tables", "fixture_bell_loot", drops=[{"item_id": item, "chance": 1, "quantity": 1}])
        diagnostic = f"loot_tables.json: fixture_bell_loot: drops[0].item_id: retired item '{item}'"
    elif edge == "pool":
        replace_row(pack, "inventory_pools", "fixture_quay_stock", tier_1_items=[item])
        diagnostic = f"inventory_pools.json: fixture_quay_stock: tier_1_items: retired items reference '{item}'"
    elif edge == "hidden":
        replace_row(
            pack,
            "locations",
            "fixture_quay",
            hidden_elements=[{"id": item, "discover_skill": "perception", "dc": 12, "description": "A stone hums."}],
        )
        diagnostic = f"locations.json: fixture_quay: hidden_elements.id: retired items reference '{item}'"
    else:
        replace_row(pack, "spells", "arcane_invisibility", retired={}, creates_item={"item_id": item, "quantity": 1})
        diagnostic = f"spells.json: arcane_invisibility: creates_item.item_id: retired items reference '{item}'"

    assert content_check.main() == 1
    assert diagnostic in capsys.readouterr().out


@pytest.mark.parametrize(
    "field", ["giver", "completion_conditions.npc", "completion_conditions.sources", "completion_conditions.items[0]"]
)
def test_retired_quest_refuses_a_retired_requirement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], field: str
) -> None:
    import content_check  # type: ignore[import-not-found]

    pack = scratch_pack(tmp_path, monkeypatch)
    npc = "fixture_pip"
    if not field.endswith(".items[0]"):
        replace_row(pack, "npcs", npc, retired={})
    path = pack / "quests.json"
    quests = json.loads(path.read_text())
    quest = next(row for row in quests if row["id"] == "fixture_lamp_rounds")
    quest["retired"] = {}
    if field == "giver":
        quest["giver"] = npc
    elif field.endswith(".npc"):
        field = "stages[0]." + field
        quest["stages"][0]["completion_conditions"] = {"type": "npc_interaction", "npc": npc, "topic": "lamps"}
    elif field.endswith(".items[0]"):
        field = "stages[0]." + field
        item = "ward_stone"
        replace_row(pack, "items", item, retired={})
        replace_row(pack, "recipes", item, retired={})
        quest["stages"][0]["completion_conditions"] = {
            "type": "item_discovered",
            "items": [item],
            "location": "fixture_quay",
        }
    else:
        field = "stages[0]." + field
        quest["stages"][0]["completion_conditions"] = {
            "type": "knowledge_acquired",
            "sources": [npc],
            "required_info": ["lamps"],
        }
    path.write_text(json.dumps(quests))
    assert content_check.main() == 1
    assert f"quests.json: fixture_lamp_rounds: {field}: retired " in capsys.readouterr().out


async def test_seed_counts_pending_and_sold_consignments_until_collection(
    authored_release: Path,
    fresh_migrated_db: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    rolls,
) -> None:
    from acceptance.merchant_harness import (
        PIP,
        SUPPLY_LANE,
        SWORD,
        fund_merchant,
        merchant_row,
        merchant_session,
        rows,
    )
    from acceptance.test_consignment import consign, consignment_offer, receipt_data
    from aethos_clock_fixture import dial_instant

    import aethos_clock
    import db_mutations_merchant

    content = authored_release
    replace_row(content, "items", "shortsword_basic", value_base=90)
    first = await apply(fresh_migrated_db)
    from session_versions import capture

    assert (await capture()).content_release_id == first
    from production_preflight import load_catalogs

    await load_catalogs("agent")
    day = 10
    monkeypatch.setattr(aethos_clock, "now", lambda: dial_instant(10, day=day))
    monkeypatch.setattr(db_mutations_merchant, "aethos_today", lambda: day)
    async with merchant_session(npc=PIP, location=SUPPLY_LANE, disposition="friendly", held=3) as sale:
        await fund_merchant(PIP, 0)
        with rolls({4: [1, 2]}):
            sold = await consign(sale)
            pending = await consign(sale)
        day = sold["sale_day"]
        assert [entry["status"] for entry in receipt_data(await sale.ledger(PIP))["entries"]] == ["ready", "pending"]
        state = await merchant_row(PIP)
        replace_row(content, "npcs", PIP, retired={})
        with pytest.raises(SystemExit) as refusal:
            await apply(fresh_migrated_db)
        assert refusal.value.code == 1
        assert f"npcs.json: {PIP}: retired: merchant still holds 2 consigned entries" in capsys.readouterr().out
        assert [row["id"] for row in await release_history(fresh_migrated_db)] == [first]
        assert await merchant_row(PIP) == state
        assert receipt_data(await sale.collect(PIP, sold["consignment_id"]))["status"] == "collected"
        day = pending["sale_day"]
        assert receipt_data(await sale.collect(PIP, pending["consignment_id"]))["status"] == "collected"
        stale_quote = await consignment_offer(sale)
        inventory = (await rows(sale.player_id))[1]
        assert await apply(fresh_migrated_db) != first
        refused = await sale.sell(SWORD, PIP, 1, stale_quote)
        assert refused.is_error and f"Merchant {PIP} is retired" in refused.output
        assert (await rows(sale.player_id))[1] == inventory


async def test_seed_waits_for_the_first_consignment_write(
    authored_release: Path,
    fresh_migrated_db: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import asyncio

    from acceptance.merchant_harness import (
        PIP,
        SUPPLY_LANE,
        SWORD,
        fund_merchant,
        merchant_session,
        wait_for_merchant_readers,
    )
    from acceptance.test_consignment import consignment_offer, receipt_data

    import db_mutations_merchant
    from session_versions import capture

    content = authored_release
    replace_row(content, "items", SWORD, value_base=90)
    first = await apply(fresh_migrated_db)
    assert (await capture()).content_release_id == first
    before_record_sale = asyncio.Event()
    allow_record_sale = asyncio.Event()
    record_sale = db_mutations_merchant.record_sale

    async def paused_record_sale(*args, **kwargs) -> None:
        before_record_sale.set()
        await allow_record_sale.wait()
        await record_sale(*args, **kwargs)

    monkeypatch.setattr(db_mutations_merchant, "record_sale", paused_record_sale)
    async with merchant_session(npc=PIP, location=SUPPLY_LANE, disposition="friendly", held=1) as sale:
        await fund_merchant(PIP, 0)
        quote = await consignment_offer(sale)
        accepted = asyncio.create_task(sale.sell(SWORD, PIP, 1, quote))
        try:
            await asyncio.wait_for(before_record_sale.wait(), 15)
            replace_row(content, "npcs", PIP, retired={})

            async def retirement_refusal() -> None:
                with pytest.raises(SystemExit) as refusal:
                    await apply(fresh_migrated_db)
                assert refusal.value.code == 1

            seeding = asyncio.create_task(retirement_refusal())
            try:
                await wait_for_merchant_readers(1)
                assert not seeding.done()
            finally:
                allow_record_sale.set()
                await seeding
            assert receipt_data(await accepted)["status"] == "consigned"
        finally:
            allow_record_sale.set()
            await accepted
        assert f"npcs.json: {PIP}: retired: merchant still holds 1 consigned entries" in capsys.readouterr().out
        assert [row["id"] for row in await release_history(fresh_migrated_db)] == [first]


@pytest.mark.parametrize(
    ("catalog", "field", "target_catalog", "target"),
    [
        ("errand_templates", "valid_destinations", "locations", "fixture_fallow"),
        ("scenes", "entry_conditions.location", "locations", "fixture_fallow"),
        ("gods", "temple_locations", "locations", "fixture_fallow"),
        ("factions", "territory", "locations", "fixture_fallow"),
        ("mentor_variants", "mentor_id", "npcs", "fixture_pip"),
        ("training_programs", "mentor_id", "npcs", "fixture_pip"),
        ("recipes", "discovery_sources", "npcs", "fixture_pip"),
        ("archetype_abilities", "spell_id", "spells", "arcane_invisibility"),
    ],
)
def test_retirement_rejects_catalog_edges(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    catalog: str,
    field: str,
    target_catalog: str,
    target: str,
) -> None:
    import content_check  # type: ignore[import-not-found]

    pack = scratch_pack(tmp_path, monkeypatch)
    if target_catalog == "locations":
        path = pack / "locations.json"
        locations = json.loads(path.read_text())
        for row in locations:
            row["exits"] = {label: edge for label, edge in row["exits"].items() if edge["destination"] != target}
        path.write_text(json.dumps(locations))
    mark = {"successor": "fixture_road"} if target_catalog == "locations" else {}
    replace_row(pack, target_catalog, target, retired=mark)
    path = pack / f"{catalog}.json"
    rows = json.loads(path.read_text())
    source = next(row for row in rows if "spell_id" in row) if field == "spell_id" else rows[0]
    if field == "entry_conditions.location":
        source.setdefault("entry_conditions", {})["location"] = target
    elif field in {"valid_destinations", "temple_locations", "territory", "discovery_sources"}:
        source[field] = [target]
    else:
        source[field] = target
    path.write_text(json.dumps(rows))

    assert content_check.main() == 1
    identity = source["god_id"] if catalog == "gods" else source["id"]
    diagnostic_field = "/mentor_id" if catalog == "training_programs" else field
    diagnostic = f"{catalog}.json: {identity}: {diagnostic_field}: retired {target_catalog} reference '{target}'"
    assert diagnostic in capsys.readouterr().out


@pytest.mark.parametrize("exists", [True, False], ids=["retired-quest", "unknown-quest"])
def test_quest_lore_only_requires_a_known_quest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], exists: bool
) -> None:
    import content_check  # type: ignore[import-not-found]

    pack = scratch_pack(tmp_path, monkeypatch)
    target = "fixture_lamp_rounds" if exists else "missing_lore_quest"
    replace_row(pack, "quests", "fixture_lamp_rounds", retired={})
    npcs = pack / "npcs.json"
    rows = json.loads(npcs.read_text())
    source = rows[0]
    source["knowledge"]["quest_triggered"] = {"quest": target, "stage": 0, "reveals": "Listen for a bell."}
    npcs.write_text(json.dumps(rows))

    assert content_check.main() == (0 if exists else 1)
    if not exists:
        assert f"knowledge.quest_triggered.quest: unknown quests reference '{target}'" in capsys.readouterr().out


def test_merchant_rumor_may_name_a_retired_quest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import content_check  # type: ignore[import-not-found]

    pack = scratch_pack(tmp_path, monkeypatch)
    npcs = json.loads((pack / "npcs.json").read_text())
    rumor = next(row for row in npcs if "itinerary" in row)["itinerary"]["rumors"][0]
    replace_row(pack, "quests", rumor["quest_id"], retired={})

    assert content_check.main() == 0, capsys.readouterr().out


@pytest.mark.parametrize("edge", ["witness", "feature", "rumor_item", "disposition", "starting_spell"])
def test_indirect_references_refuse_retired_rows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], edge: str
) -> None:
    import content_check  # type: ignore[import-not-found]

    pack = scratch_pack(tmp_path, monkeypatch)
    npcs = json.loads((pack / "npcs.json").read_text())
    traveler = next(row for row in npcs if "itinerary" in row)
    itinerary = traveler["itinerary"]
    rumor = itinerary["rumors"][0]
    if edge == "witness":
        replace_row(pack, "npcs", "fixture_lamplighter", retired={})
        diagnostic = "witness: retired npcs reference 'fixture_lamplighter'"
    elif edge == "disposition":
        replace_row(pack, "npcs", "fixture_artisan", retired={})
        diagnostic = "effects[0]: retired disposition target 'fixture_artisan'"
    elif edge == "starting_spell":
        spells = json.loads((pack / "spells.json").read_text())
        for spell in spells:
            if (spell["source"], spell["spell_tier"]) == ("arcane", "cantrip"):
                spell["retired"] = {}
        (pack / "spells.json").write_text(json.dumps(spells))
        diagnostic = "archetypes.json: mage: starting_spell_tiers: no live arcane cantrip spell"
    else:
        field, item = (
            ("feature_rotation", itinerary["feature_rotation"][0]["item_id"])
            if edge == "feature"
            else ("rumors", rumor["item_id"])
        )
        replace_row(pack, "items", item, retired={})
        diagnostic = f"npcs.json: {traveler['id']}: itinerary.{field}: references retired item '{item}'"
    assert content_check.main() == 1
    assert diagnostic in capsys.readouterr().out


def test_registered_scene_refuses_retired_and_missing_content(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import content_check  # type: ignore[import-not-found]

    pack = scratch_pack(tmp_path, monkeypatch)
    (tmp_path / "retirement_scene_registration.py").write_text(
        "from scene_encounter_registry import SceneEncounter\n"
        "def register():\n"
        "    ids = {'npcs': ('fixture_pip',), 'items': ('missing_relic',)}\n"
        "    return SceneEncounter('bell_scene', lambda state: False, ids)\n"
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    (pack / "scene_encounters.json").write_text(json.dumps({"bell_scene": "retirement_scene_registration"}))
    replace_row(pack, "npcs", "fixture_pip", retired={})
    assert content_check.main() == 1
    output = capsys.readouterr().out
    assert "scene_encounters.json: bell_scene: npcs: retired npcs reference 'fixture_pip'" in output
    assert "scene_encounters.json: bell_scene: items: unknown items reference 'missing_relic'" in output


@pytest.mark.parametrize("key", ["item", "item_id"])
def test_any_quest_reward_key_refuses_a_live_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], key: str
) -> None:
    import content_check  # type: ignore[import-not-found]

    pack = scratch_pack(tmp_path, monkeypatch)
    item = "ward_stone"
    replace_row(pack, "items", item, retired={})
    replace_row(pack, "recipes", item, retired={})
    path = pack / "quests.json"
    quests = json.loads(path.read_text())
    quest = next(row for row in quests if row["id"] == "fixture_lamp_rounds")
    quest["stages"][0]["on_complete"]["rewards"] = [{key: item, "quantity": 1}]
    path.write_text(json.dumps(quests))
    assert content_check.main() == 1
    diagnostic = f"stages[0].on_complete.rewards[0].{key}: retired reward item '{item}'"
    assert diagnostic in capsys.readouterr().out
    replace_row(pack, "quests", quest["id"], retired={})
    assert content_check.main() == 0


async def test_seed_refuses_omission_of_an_active_spell(
    authored_release: Path, fresh_migrated_db: str, capsys: pytest.CaptureFixture[str]
) -> None:
    path = authored_release / "spells.json"
    spells = json.loads(path.read_text())
    exemplar = next(row for row in spells if row["id"] == "arcane_invisibility")
    spell = "arcane_retained_spell"
    created_item = "ward_stone"
    path.write_text(
        json.dumps([*spells, {**exemplar, "id": spell, "creates_item": {"item_id": created_item, "quantity": 1}}])
    )
    first = await apply(fresh_migrated_db)

    path.write_text(json.dumps(spells))
    replace_row(authored_release, "items", created_item, retired={})
    replace_row(authored_release, "recipes", created_item, retired={})
    with pytest.raises(SystemExit) as refusal:
        await apply(fresh_migrated_db)
    assert refusal.value.code == 1
    expected = f"spells.json: {spell}: must be retired before removal (0 players)"
    assert expected in capsys.readouterr().out
    assert [row["id"] for row in await release_history(fresh_migrated_db)] == [first]
