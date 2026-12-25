# proof-family: catalog-seeding
"""Acquisition and continuation across releases through registered commands and REST."""

import json
from collections.abc import AsyncIterator
from contextlib import closing
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import httpx
import pytest
from _kismet_fate_fixtures import game_tools
from acceptance._server import mint_server_jwt, start_server
from acceptance.purification_harness import worker_services
from acceptance.release_snapshot_fixtures import apply, replace_row
from acceptance.release_snapshot_fixtures import authored_release as authored_release
from acceptance.seeds import seed_player_with_pools
from livekit.agents.llm import ToolError
from sample_fixtures import make_context, make_mock_room

import async_worker
import db
import db_mutations
import event_types as E
from activate_tools import activate
from activity_tools import begin_activity, resolve_activity
from inventory_tools import transact
from merchant_tools import query_merchant_inventory
from participant_lifecycle import _setup_party_join
from production_preflight import load_catalogs
from purchase_item import purchase_item
from query_tools import query_info
from quest_tools import update_quest
from recipe_tools import learn
from scene_tools import enter_location
from sell_item import sell_item
from session_startup import GameplayInputOwner
from session_versions import capture
from travel_tools import travel

HOLDER = "retirement_holder"
STRANGER = "retirement_stranger"
LOCATION = "fixture_quay"
QUEST = "fixture_lamp_rounds"
ITEM = RECIPE = "ward_stone"
POTION = "retirement_draught"
SPELL = "arcane_invisibility"
STUDY = {"program_id": "arcane_study", "spell_id": SPELL}


def tools(player_id: str, *, session=None) -> Any:
    if session is None:
        session = make_context(player_id, location_id=LOCATION).userdata
    return game_tools(
        session,
        activate,
        begin_activity,
        enter_location,
        resolve_activity,
        purchase_item,
        sell_item,
        learn,
        query_info,
        query_merchant_inventory,
        transact,
        travel,
        update_quest,
    )


def retire_destination(content: Path) -> None:
    path = content / "locations.json"
    rows = json.loads(path.read_text())
    for row in rows:
        row["exits"] = {
            direction: route for direction, route in row["exits"].items() if route["destination"] != "fixture_fallow"
        }
    path.write_text(json.dumps(rows))
    replace_row(
        content, "locations", "fixture_fallow", retired={"successor": "fixture_road"}, navigation="established_road"
    )


@pytest.fixture
async def retired_release(authored_release: Path, fresh_migrated_db: str) -> AsyncIterator[str]:
    content = authored_release
    quest_path = content / "quests.json"
    quests = json.loads(quest_path.read_text())
    quest = next(row for row in quests if row["id"] == QUEST)
    stage = quest["stages"][0]
    stage["on_complete"].update(
        rewards=[{"item_id": ITEM, "quantity": 1}], xp=13, world_effects=["set_flag:lamps_done:true"]
    )
    quest["stages"] = [stage]
    quest["global_hints"] = {stage["id"]: quest["global_hints"][stage["id"]]}
    quest_path.write_text(json.dumps(quests))

    material = {"material_id": "iron_ingot", "quantity": 1, "tier_minimum": 1, "substitutable": False}
    replace_row(
        content,
        "recipes",
        RECIPE,
        tier="basic",
        workspace_required="field",
        tainted_materials=False,
        crafting_dc=1,
        materials=[material],
    )
    replace_row(content, "items", ITEM, rarity="common", value_base=10)
    replace_row(content, "npcs", "fixture_guide", inventory_pool="fixture_quay_stock")
    quest = replace_row(content, "quests", "fixture_raise_signal")
    stage = quest["stages"][0]
    effects = stage["on_complete"]["world_effects"]
    effects.remove("move_npc:fixture_guide:fixture_signal_loft")
    replace_row(content, "quests", quest["id"], stages=quest["stages"])
    replace_row(content, "npcs", "fixture_pip", schedule={"00:00-24:00": LOCATION})
    npc_state = content / "npc_state.json"
    original = json.loads(npc_state.read_text())
    npc_state.write_text(json.dumps([*original, {**original[0], "npc_id": "fixture_pip", "name": "Pip"}]))
    path = content / "items.json"
    items = json.loads(path.read_text())
    potion = next(row for row in items if row["id"] == "healing_potion")
    items.append({**potion, "id": POTION, "name": "Old Stock Draught"})
    path.write_text(json.dumps(items))

    first = await apply(fresh_migrated_db)
    assert (await capture()).content_release_id == first
    await load_catalogs("agent")
    pool = await db.get_pool()
    for player in (HOLDER, STRANGER):
        await seed_player_with_pools(pool, player_id=player, class_="mage", location_id=LOCATION)
        await pool.execute("UPDATE players SET data=data || '{\"level\":3}'::jsonb WHERE player_id=$1", player)

    owner = tools(HOLDER)
    visible = await owner("enter_location", location_id=LOCATION)
    assert "fixture_pip" in {row["id"] for row in visible["npcs"]}
    assert "fixture_pip" in {row["id"] for row in visible["targets"]}
    assert (await owner("update_quest", quest_id=QUEST, new_stage_id=0))["new_stage"] == 0
    assert (await owner("learn", kind="spell", id=SPELL, source="discovery"))["learned"] == SPELL
    assert (await owner("learn", kind="recipe", id=RECIPE, source="discovery"))["learned"] == RECIPE
    await owner("transact", item_id=ITEM, action="exchange", delta=1)
    await owner("transact", item_id=POTION, action="exchange", delta=1)
    await pool.execute("UPDATE players SET data=jsonb_set(data, '{hp,current}', '5') WHERE player_id=$1", HOLDER)
    for player in (HOLDER, STRANGER):
        await db_mutations.add_inventory_item(player, "iron_ingot", 4, tainted=False)
    queued = await owner("begin_activity", activity={"kind": "crafting", "recipe_id": RECIPE})

    for catalog, identity in (
        ("spells", "arcane_detect_magic"),
        ("items", ITEM),
        ("items", POTION),
        ("recipes", RECIPE),
        ("spells", SPELL),
        ("quests", QUEST),
        ("npcs", "fixture_pip"),
    ):
        replace_row(content, catalog, identity, retired={})
    retire_destination(content)
    second = await apply(fresh_migrated_db)
    await db.close_all()
    assert (await capture()).content_release_id == second
    await load_catalogs("agent")
    await db_mutations.update_activity(queued["activity_id"], {"resolve_at": "2000-01-01T00:00:00Z"})
    yield fresh_migrated_db


async def test_named_retired_content_is_refused(retired_release: str) -> None:
    from acceptance.merchant_harness import rows

    room = make_mock_room()
    session = make_context(STRANGER, location_id=LOCATION, room=room).userdata
    caller = tools(STRANGER, session=session)
    before = await rows(STRANGER)
    scene = await caller("enter_location", location_id=LOCATION)
    assert all(quest["id"] != QUEST for npc in scene["npcs"] for quest in npc.get("quest_offers", []))
    cases = [
        ("update_quest", {"quest_id": QUEST, "new_stage_id": 0}, f"Quest '{QUEST}' is retired"),
        ("learn", {"kind": "spell", "id": SPELL, "source": "discovery"}, f"Spell {SPELL} is retired"),
        ("learn", {"kind": "recipe", "id": RECIPE, "source": "discovery"}, f"Recipe {RECIPE} is retired"),
        (
            "begin_activity",
            {
                "activity": {
                    "kind": "experiment",
                    "intended_output": ITEM,
                    "materials": [{"material_id": "iron_ingot", "quantity": 1}],
                }
            },
            f"Recipe {RECIPE} is retired",
        ),
        ("transact", {"item_id": ITEM, "delta": 1, "action": "exchange"}, f"Item '{ITEM}' is retired"),
        ("begin_activity", {"activity": {"kind": "training", **STUDY}}, f"Spell {SPELL} is retired"),
        ("query_merchant_inventory", {"npc_id": "fixture_pip"}, "Merchant fixture_pip is retired"),
        (
            "travel",
            {"destination_id": "fixture_fallow", "mode": "compressed"},
            "Destination 'fixture_fallow' is retired",
        ),
    ]
    for name, arguments, diagnostic in cases:
        with pytest.raises(ToolError, match=diagnostic):
            await caller(name, **arguments)
        assert await rows(STRANGER) == before
        pool = await db.get_pool()
        for table in (
            "player_quests",
            "character_spells",
            "player_known_recipes",
            "training_activities",
            "async_activities",
        ):
            assert not await pool.fetchval(f"SELECT 1 FROM {table} WHERE player_id=$1", STRANGER)
        room.local_participant.publish_data.assert_not_called()


async def test_holder_finishes_retired_quest_and_keeps_its_item(retired_release: str) -> None:
    owner = tools(HOLDER)
    used = await owner("activate", id=f"consume:{POTION}")
    assert used["healing_results"][0]["healed"] > 0
    assert (await owner("activate", id=SPELL))["effect"]
    room = make_mock_room()
    packets = []
    room.local_participant.publish_data.side_effect = lambda raw, **kwargs: packets.append(json.loads(raw))
    room.remote_participants = {STRANGER: MagicMock(identity=STRANGER)}
    session = make_context(HOLDER, location_id=LOCATION, room=room).userdata
    lifecycle = _setup_party_join(room, session)
    session.multiplayer_owner = GameplayInputOwner(lifecycle, MagicMock(), MagicMock())
    try:
        assert await lifecycle.authorize(STRANGER) is not None
        result = await tools(HOLDER, session=session)("update_quest", quest_id=QUEST, new_stage_id=1)
    finally:
        await lifecycle.aclose()
    assert result["completed"]
    (quest_event,) = [packet for packet in packets if packet["type"] == E.QUEST_UPDATED]
    assert quest_event["members"] == {HOLDER: {"completed": True}}
    assert {packet["player_id"] for packet in packets if packet["type"] == E.XP_AWARDED} == {HOLDER}
    assert {"type": "item", "item_id": ITEM, "quantity": 1} in result["rewards_applied"]
    pool = await db.get_pool()
    assert (
        await pool.fetchval(
            "SELECT (data->>'quantity')::int FROM player_inventory WHERE player_id=$1 AND item_id=$2", HOLDER, ITEM
        )
        == 2
    )
    assert not await pool.fetchval("SELECT 1 FROM player_quests WHERE player_id=$1 AND quest_id=$2", STRANGER, QUEST)
    assert not await pool.fetchval("SELECT 1 FROM player_inventory WHERE player_id=$1 AND item_id=$2", STRANGER, ITEM)
    assert await pool.fetchval("SELECT data->'flags'->>'lamps_done' FROM players WHERE player_id=$1", STRANGER) is None
    assert await pool.fetchval("SELECT data->>'xp' FROM players WHERE player_id=$1", STRANGER) == "0"
    sold = await owner("sell_item", item_id=ITEM, npc_id="fixture_guide", quantity=1)
    assert sold["status"] == "sold"
    stranger = tools(STRANGER)
    refused = await stranger("purchase_item", item_id=ITEM, npc_id="fixture_guide", quantity=1)
    assert (refused["status"], refused["reason"]) == ("refused", "retired_item")
    visible = await stranger("enter_location", location_id=LOCATION)
    assert "fixture_pip" not in {row["id"] for row in visible["npcs"]}
    assert "fixture_pip" not in {row["id"] for row in visible["targets"]}


async def test_queued_craft_resolves_and_owner_can_craft_again(retired_release: str) -> None:
    pool = await db.get_pool()
    first = await pool.fetchval("SELECT id FROM async_activities WHERE player_id=$1", HOLDER)
    owner = tools(HOLDER)

    with worker_services():
        assert await async_worker.resolve_due_activities() == 1
    collected = await owner("resolve_activity", kind="crafting", id=first, decision="keep")
    assert collected["item_id"] == ITEM

    later = await owner("begin_activity", activity={"kind": "crafting", "recipe_id": RECIPE})
    assert later["activity_id"] != first
    await db_mutations.update_activity(later["activity_id"], {"resolve_at": "2000-01-01T00:00:00Z"})
    with worker_services():
        assert await async_worker.resolve_due_activities() == 1
    collected = await owner("resolve_activity", kind="crafting", id=later["activity_id"], decision="keep")
    assert collected["item_id"] == ITEM


async def test_http_activity_offers_and_creation_admit_only_existing_owners(retired_release: str) -> None:
    with closing(start_server(retired_release)) as startup:
        server = next(startup)
        async with httpx.AsyncClient(base_url=server["base_url"], timeout=15) as client:
            for player in (STRANGER, HOLDER):
                auth = {"Authorization": f"Bearer {mint_server_jwt(player_id=player)}"}
                offers = await client.get("/api/activity-templates", headers=auth)
                offers.raise_for_status()
                groups = {group["type"]: group["items"] for group in offers.json()["groups"]}
                assert any(row["id"] == RECIPE for row in groups["crafting"]) == (player == HOLDER)
                arcane = next(row for row in groups["training"] if row["id"] == STUDY["program_id"])
                assert SPELL not in arcane["params"]["studiable_spell_ids"]
                if player == HOLDER:
                    with worker_services():
                        assert await async_worker.resolve_due_activities() == 1
                    response = await client.post(
                        "/api/activities", headers=auth, json={"type": "crafting", "parameters": {"recipe_id": RECIPE}}
                    )
                    response.raise_for_status()
                    assert response.json()["activity_id"]
                    continue
                for kind, params, diagnostic in (
                    ("crafting", {"recipe_id": RECIPE}, f"Recipe {RECIPE} is retired and cannot be crafted."),
                    ("training", STUDY, f"Spell {SPELL} is retired and cannot be studied."),
                ):
                    response = await client.post(
                        "/api/activities", headers=auth, json={"type": kind, "parameters": params}
                    )
                    assert (response.status_code, response.json()["error"]) == (400, diagnostic)


async def test_study_keeps_running_then_reopens_remaining_cycles(
    authored_release: Path, fresh_migrated_db: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from functools import partial
    from unittest.mock import AsyncMock

    from _training_cycle_fixtures import DUE, choose_training, reach_midpoint, start_program
    from acceptance.test_artificer_slot_e2e import _errand_setup
    from sample_fixtures import FixedRng

    import async_worker_training
    import character_spells
    from db_activity_queries import get_activity
    from db_training import get_training_activity
    from dialogue_parser import Segment

    async def finish(activity_id: str, player_id: str = HOLDER) -> None:
        pool = await db.get_pool()
        waiting = await reach_midpoint(pool, activity_id)
        await choose_training(player_id, activity_id, waiting["data"]["decision_options"][0]["id"])
        await pool.execute(DUE, activity_id)
        assert await async_worker_training.advance_training_cycles() == 1

    narrator = AsyncMock(
        return_value=([Segment(character="DM_NARRATOR", emotion="neutral", text="Set.")], "Set.", "Set.")
    )
    for name, stub in (
        ("generate_activity_narration", narrator),
        ("generate_notification_hook", AsyncMock(return_value="Set.")),
        ("synthesize_segments", AsyncMock()),
        ("send_push_notification", AsyncMock()),
    ):
        monkeypatch.setattr(async_worker_training, name, stub)

    content = authored_release
    template_path = content / "errand_templates.json"
    original = template_path.read_text()
    templates = json.loads(original)
    scout = next(row for row in templates if row["id"] == "scout")
    scout["valid_destinations"].append("fixture_fallow")
    template_path.write_text(json.dumps(templates))
    replace_row(content, "locations", "fixture_fallow", danger_level=3)
    replace_row(content, "training_programs", "perception_drills", mentor_id="fixture_pip")

    first = await apply(fresh_migrated_db)
    assert (await capture()).content_release_id == first
    await load_catalogs("agent")
    pool = await db.get_pool()
    await seed_player_with_pools(pool, player_id=HOLDER, class_="mage", location_id="fixture_training_yard")
    await pool.execute("UPDATE players SET data=data || '{\"level\":3}'::jsonb WHERE player_id=$1", HOLDER)
    started = await start_program(HOLDER, **STUDY)
    errand_params = await _errand_setup(pool, STRANGER, location_id=LOCATION, destination="fixture_fallow")
    await pool.execute("UPDATE players SET data=data || '{\"level\":3}'::jsonb WHERE player_id=$1", STRANGER)
    errand = await tools(STRANGER)("begin_activity", activity={"kind": "companion_errand", **errand_params})
    skill = await start_program(STRANGER, "perception_drills", location_id=LOCATION)

    replace_row(content, "spells", SPELL, retired={})
    replace_row(content, "training_programs", "perception_drills", mentor_id="fixture_guide")
    replace_row(content, "npcs", "fixture_pip", retired={})
    retire_destination(content)
    template_path.write_text(original)
    second = await apply(fresh_migrated_db)
    await db.close_all()
    assert (await capture()).content_release_id == second
    await load_catalogs("agent")

    await finish(skill["activity_id"], STRANGER)
    trained = await get_training_activity(skill["activity_id"])
    assert trained is not None and trained["state"] == "complete"
    assert trained["data"]["mentor_id"] == "fixture_pip"
    assert await (await db.get_pool()).fetchval(
        "SELECT 1 FROM training_cycle_accruals WHERE activity_id=$1", skill["activity_id"]
    )
    await db_mutations.update_activity(errand["activity_id"], {"resolve_at": "2000-01-01T00:00:00Z"})
    resolve = partial(async_worker.resolve_errand_outcome, rng=FixedRng(11))
    monkeypatch.setattr(async_worker, "resolve_errand_outcome", resolve)
    with worker_services():
        assert await async_worker.resolve_due_activities() == 1
    returned = await get_activity(errand["activity_id"])
    assert returned is not None and returned["status"] == "resolved"
    facts = returned["outcome"]["narrative_context"]
    assert (facts["destination"], facts["risk_outcome"]) == ("fixture_fallow", "emergency")
    with pytest.raises(ToolError, match="destination"):
        await tools(STRANGER)("begin_activity", activity={"kind": "companion_errand", **errand_params})

    listed = await tools(HOLDER)("query_info", kind="training_programs")
    assert SPELL in next(row for row in listed["programs"] if row["id"] == STUDY["program_id"])["studiable_spell_ids"]
    listed = await tools(STRANGER)("query_info", kind="training_programs")
    assert all(SPELL not in row.get("studiable_spell_ids", []) for row in listed["programs"])
    with pytest.raises(ToolError, match=f"Spell {SPELL} is retired"):
        await tools(STRANGER)("begin_activity", activity={"kind": "training", **STUDY})
    await finish(started["activity_id"])
    assert (await character_spells.list_learning_progress(HOLDER))[0]["cycles_completed"] == 1
    with pytest.raises(ToolError, match=f"Spell {SPELL} is retired"):
        await tools(STRANGER)("begin_activity", activity={"kind": "training", **STUDY})

    another = await start_program(HOLDER, **STUDY)
    await finish(another["activity_id"])

    with closing(start_server(fresh_migrated_db)) as startup:
        server = next(startup)
        async with httpx.AsyncClient(
            base_url=server["base_url"],
            timeout=15,
            headers={"Authorization": f"Bearer {mint_server_jwt(player_id=HOLDER)}"},
        ) as client:
            offers = await client.get("/api/activity-templates")
            offers.raise_for_status()
            groups = {group["type"]: group["items"] for group in offers.json()["groups"]}
            arcane = next(row for row in groups["training"] if row["id"] == STUDY["program_id"])
            assert SPELL in arcane["params"]["studiable_spell_ids"]
            last = await client.post("/api/activities", json={"type": "training", "parameters": STUDY})
            last.raise_for_status()
    await finish(last.json()["activity_id"])
    assert {known["spell_id"] for known in await character_spells.get_known(HOLDER)} == {SPELL}
    assert await character_spells.list_learning_progress(HOLDER) == []


async def test_retired_training_elective_is_skipped_at_character_creation(
    retired_release: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from unittest.mock import AsyncMock

    import character_spells
    import creation_tools
    from session_data import CreationState

    monkeypatch.setattr(creation_tools, "generate_player_portrait", AsyncMock())
    identity = "retirement_new_mage"
    session = make_context(identity).userdata
    session.creation_state = CreationState()
    call = game_tools(session, creation_tools.set_creation_choice, creation_tools.finalize_character)
    for category, value in (("race", "human"), ("class", "mage"), ("deity", "none"), ("name", "Vale")):
        await call("set_creation_choice", category=category, value=value)
    await call("finalize_character")
    known = await character_spells.get_known(identity)
    assert {spell["spell_id"] for spell in known} == {"arcane_bolt", "arcane_mage_hand"}


async def test_defeat_does_not_return_player_to_retired_battlefield(retired_release: str) -> None:
    import db_queries
    from resurrection import resurrect_on_defeat

    async with db.transaction() as conn:
        await conn.execute(
            "UPDATE players SET data=jsonb_set(data, '{location_id}', to_jsonb($2::text)) WHERE player_id=$1",
            STRANGER,
            "fixture_fallow",
        )
        player = await db_queries.get_player(STRANGER, conn=conn)
        assert player is not None
        context = await resurrect_on_defeat({**player, "player_id": STRANGER}, combat_cleared=True, conn=conn)
    player = await db_queries.get_player(STRANGER)
    assert player is not None
    assert context["anchor"] == player["location_id"]
    assert player["location_id"] == "fixture_inn"
    assert player["hp"]["current"] > 0


async def test_purification_refuses_to_make_a_new_retired_item(authored_release: Path, fresh_migrated_db: str) -> None:
    from acceptance.merchant_harness import rows

    item, output, spell = "salvageable_weapon", "battleaxe_common", "divine_dispel_corruption"
    path = authored_release / "inventory_pools.json"
    pools = json.loads(path.read_text())
    for pool in pools:
        pool["tier_2_items"] = [entry for entry in pool["tier_2_items"] if entry["item_id"] != output]
    path.write_text(json.dumps(pools))
    replace_row(authored_release, "items", output, retired={})
    await apply(fresh_migrated_db)
    await capture()
    await load_catalogs("agent")
    pool = await db.get_pool()
    await seed_player_with_pools(pool, player_id=HOLDER, class_="artificer", location_id=LOCATION)
    await seed_player_with_pools(pool, player_id=STRANGER, class_="cleric", location_id=LOCATION)
    await pool.execute("UPDATE players SET data=data || '{\"level\":12}'::jsonb WHERE player_id=$1", STRANGER)
    await tools(STRANGER)("learn", kind="spell", id=spell, source="discovery")
    for player in (HOLDER, STRANGER):
        await db_mutations.add_inventory_item(player, item, 1, tainted=True)
    for player, name, arguments in (
        (HOLDER, "begin_activity", {"activity": {"kind": "purification", "item_id": item, "quantity": 1}}),
        (STRANGER, "activate", {"id": spell, "target_id": f"item:{STRANGER}:{item}"}),
    ):
        before = await rows(player)
        with pytest.raises(ToolError, match=f"Purification produces retired item '{output}'"):
            await tools(player)(name, **arguments)
        assert await rows(player) == before
