import json

import pytest
from sample_fixtures import craft_bounds_stub, make_db_mod

from crafting_tools import _rent_workspace_impl, _start_crafting_project_impl
from errand_tools import _dispatch_companion_errand_impl, _resolve_companion_errand_impl

from . import (
    guest_context,
    module,
    player_by_id,
    pricing,
    revocable_context,
    revoke_after,
    smith_queries,
    transaction_probe,
)


def _errand_player_by_id(player_id: str, **kwargs: object) -> dict:
    player = player_by_id(player_id, **kwargs)
    if player_id == "player_1":
        player["companion"] = {"assigned_id": "fixture_kite"}
    return player


def _guest_claim(slot):
    async def claim(player_id, activity_type, *, conn):
        assert player_id == "player_2"
        return slot

    activity = module(claim_activity_slot=None)
    activity.claim_activity_slot.side_effect = claim
    return activity


@pytest.mark.asyncio
async def test_guest_dispatch_uses_own_companion_and_slot():
    context, actor = guest_context()
    queries = module(get_player=None)
    queries.get_player.side_effect = _errand_player_by_id
    content = module(
        get_errand_template={
            "duration_min_seconds": 100,
            "duration_max_seconds": 100,
        },
    )
    activity = _guest_claim("companion")
    mutations = module(create_async_activity="guest_errand")
    guest_db, _ = make_db_mod()
    guest_db.get_pool = module(get_pool=module(fetchval=None)).get_pool
    with actor:
        result = json.loads(
            await _dispatch_companion_errand_impl(
                context,
                "fixture_rook",
                "scout",
                "fixture_outer_quay",
                queries_mod=queries,
                content_mod=content,
                activity_mod=activity,
                mutations_mod=mutations,
                db_mod=guest_db,
            )
        )
    assert result["activity_id"] == "guest_errand"
    assert mutations.create_async_activity.await_args.args[0] == "player_2"


@pytest.mark.asyncio
async def test_guest_resolves_own_errand_and_cached_result():
    context, actor = guest_context()
    activity = module(
        get_activity={
            "player_id": "player_2",
            "status": "in_progress",
            "resolve_at": None,
            "parameters": {"errand_type": "scout"},
            "outcome": None,
        }
    )
    queries = module(get_player=None)
    queries.get_player.side_effect = player_by_id
    mutations = module(update_activity=None)
    relation = module(cached_effective_rank=0, apply_errand_affinity=None)

    async def outcome(*_):
        return {"tier": "success", "relationship_change": 1}

    with actor:
        result = json.loads(
            await _resolve_companion_errand_impl(
                context,
                "guest_errand",
                db_mod=make_db_mod()[0],
                activity_mod=activity,
                queries_mod=queries,
                mutations_mod=mutations,
                companion_rel_mod=relation,
                resolve_fn=outcome,
            )
        )
    assert result["tier"] == "success"
    assert relation.apply_errand_affinity.await_args.args[0] == "player_2"
    assert mutations.update_activity.await_args.args[0] == "guest_errand"


@pytest.mark.asyncio
async def test_guest_rents_workspace_with_own_gold_and_disposition():
    context, actor = guest_context()
    queries = smith_queries("friendly")
    mutations = module(create_workspace_rental="guest_rental")
    inventory = module(debit_player_gold={"new_balance": 13.0})
    with actor:
        result = json.loads(
            await _rent_workspace_impl(
                context,
                "forge_laboratory",
                "grimjaw",
                2,
                db_mod=make_db_mod()[0],
                queries_mod=queries,
                relationship_queries_mod=queries,
                mutations_mod=mutations,
                inv_mutations_mod=inventory,
                pricing_mod=pricing(),
                content_mod=module(
                    get_npc=None,
                    get_location={
                        "id": "fixture_quay",
                        "settlement_tier": "city",
                        "tags": ["forge", "laboratory"],
                    },
                ),
            )
        )
    assert result["workspace_type"] == "forge_laboratory"
    assert inventory.debit_player_gold.await_args.args[0] == "player_2"
    assert [call.args[0] for call in mutations.create_workspace_rental.await_args_list] == ["player_2", "player_2"]


@pytest.mark.asyncio
async def test_guest_crafts_from_own_recipe_materials_and_slot():
    context, actor = guest_context()
    queries = module(
        get_player=None,
        get_player_known_recipe_ids=None,
        read_workspace_access=None,
        get_player_inventory=[],
        get_inventory_snapshot={"player_id": "player_2", "inventory_revision": "1", "inventory": []},
        get_player_materials=None,
    )
    queries.blessed_craft_bounds = craft_bounds_stub("player_2")
    queries.get_player.side_effect = player_by_id
    queries.get_player_known_recipe_ids.side_effect = lambda player_id, **_: (
        {"iron_sword"} if player_id == "player_2" else set()
    )
    queries.read_workspace_access.side_effect = lambda player_id, *_, **__: (
        ["field", "forge"] if player_id == "player_2" else ["field"]
    )
    queries.get_player_materials.side_effect = lambda player_id, **_: (
        {"iron_ingot": 2} if player_id == "player_2" else {}
    )
    activity = _guest_claim("crafting")
    mutations = module(consume_player_materials=None, create_async_activity="guest_craft")
    recipe = {
        "id": "iron_sword",
        "name": "Iron Sword",
        "tier": "trained",
        "workspace_required": "forge",
        "materials": [{"material_id": "iron_ingot", "quantity": 2, "tier_minimum": 1, "substitutable": False}],
        "tainted_materials": False,
        "output_item": "iron_sword",
        "crafting_dc": 12,
        "crafting_npc_id": "fixture_artisan",
        "duration_min_seconds": 900,
        "duration_max_seconds": 1800,
    }
    with actor:
        result = json.loads(
            await _start_crafting_project_impl(
                context,
                "iron_sword",
                db_mod=make_db_mod()[0],
                queries_mod=queries,
                crafting_queries_mod=queries,
                mutations_mod=mutations,
                activity_mod=activity,
                recipes_mod=module(get_recipe=recipe, require_crafting_npc=None),
                materials_mod=module(
                    get_materials_catalog={"iron_ingot": {"id": "iron_ingot", "category": "metal", "tier": 1}}
                ),
            )
        )
    assert result["activity_id"] == "guest_craft"
    queries.get_inventory_snapshot.assert_awaited_once_with("player_2")
    assert mutations.consume_player_materials.await_args.args[0] == "player_2"
    assert mutations.create_async_activity.await_args.args[0] == "player_2"


@pytest.mark.asyncio
async def test_revoked_guest_cannot_receive_cached_errand_result():
    context, actor, revocation = revocable_context()
    activity = module(get_activity={"player_id": "player_2", "outcome": {"tier": "success"}})
    revoke_after(activity.get_activity, revocation)
    with actor, pytest.raises(RuntimeError, match="stale generation"):
        await _resolve_companion_errand_impl(context, "guest_errand", db_mod=make_db_mod()[0], activity_mod=activity)


@pytest.mark.asyncio
async def test_stale_errand_create_activity():
    context, actor, revocation = revocable_context()
    queries = module(get_player=None)
    queries.get_player.side_effect = _errand_player_by_id
    content = module(
        get_errand_template={
            "duration_min_seconds": 100,
            "duration_max_seconds": 100,
        },
    )
    activity = _guest_claim("companion")
    mutations = module(create_async_activity="guest_errand")
    revoke_after(activity.claim_activity_slot, revocation)
    tx_db, tx_state = transaction_probe()
    tx_db.get_pool = module(get_pool=module(fetchval=None)).get_pool
    with actor, pytest.raises(RuntimeError, match="stale generation"):
        await _dispatch_companion_errand_impl(
            context,
            "fixture_rook",
            "scout",
            "fixture_outer_quay",
            queries_mod=queries,
            content_mod=content,
            activity_mod=activity,
            mutations_mod=mutations,
            db_mod=tx_db,
        )
    mutations.create_async_activity.assert_not_awaited()
    assert tx_state["rolled_back"]
    assert not tx_state["committed"]


@pytest.mark.asyncio
async def test_stale_errand_update_activity():
    context, actor, revocation = revocable_context()
    activity = module(
        get_activity={
            "player_id": "player_2",
            "status": "in_progress",
            "resolve_at": None,
            "parameters": {"errand_type": "scout"},
            "outcome": None,
        }
    )
    queries = module(get_player=None)
    queries.get_player.side_effect = player_by_id
    mutations = module(update_activity=None)
    relation = module(cached_effective_rank=0, apply_errand_affinity=None)

    async def outcome(*_):
        return {"tier": "success", "relationship_change": 1}

    revoke_after(relation.apply_errand_affinity, revocation)
    tx_db, tx_state = transaction_probe()
    with actor, pytest.raises(RuntimeError, match="stale generation"):
        await _resolve_companion_errand_impl(
            context,
            "guest_errand",
            db_mod=tx_db,
            activity_mod=activity,
            queries_mod=queries,
            mutations_mod=mutations,
            companion_rel_mod=relation,
            resolve_fn=outcome,
        )
    mutations.update_activity.assert_not_awaited()
    assert tx_state["rolled_back"]
    assert not tx_state["committed"]
    relation.apply_errand_affinity.assert_awaited_once()


@pytest.mark.asyncio
async def test_stale_workspace_last_rental():
    context, actor, revocation = revocable_context()
    queries = smith_queries("friendly")
    mutations = module(create_workspace_rental="guest_rental")
    inventory = module(debit_player_gold={"new_balance": 13.0})
    revoke_after(inventory.debit_player_gold, revocation)
    tx_db, tx_state = transaction_probe()
    with actor, pytest.raises(RuntimeError, match="stale generation"):
        await _rent_workspace_impl(
            context,
            "forge_laboratory",
            "grimjaw",
            2,
            db_mod=tx_db,
            queries_mod=queries,
            relationship_queries_mod=queries,
            mutations_mod=mutations,
            inv_mutations_mod=inventory,
            pricing_mod=pricing(),
            content_mod=module(
                get_npc=None,
                get_location={
                    "id": "fixture_quay",
                    "settlement_tier": "city",
                    "tags": ["forge", "laboratory"],
                },
            ),
        )
    assert mutations.create_workspace_rental.await_count == 2
    assert tx_state["rolled_back"]
    assert not tx_state["committed"]


@pytest.mark.asyncio
async def test_stale_crafting_create_activity():
    context, actor, revocation = revocable_context()
    queries = module(
        get_player=None,
        get_player_known_recipe_ids=None,
        read_workspace_access=None,
        get_player_inventory=[],
        get_inventory_snapshot={"player_id": "player_2", "inventory_revision": "1", "inventory": []},
        get_player_materials=None,
    )
    queries.blessed_craft_bounds = craft_bounds_stub("player_2")
    queries.get_player.side_effect = player_by_id
    queries.get_player_known_recipe_ids.side_effect = lambda player_id, **_: (
        {"iron_sword"} if player_id == "player_2" else set()
    )
    queries.read_workspace_access.side_effect = lambda player_id, *_, **__: (
        ["field", "forge"] if player_id == "player_2" else ["field"]
    )
    queries.get_player_materials.side_effect = lambda player_id, **_: (
        {"iron_ingot": 2} if player_id == "player_2" else {}
    )
    activity = _guest_claim("crafting")
    mutations = module(consume_player_materials=None, create_async_activity="guest_craft")
    recipe = {
        "id": "iron_sword",
        "name": "Iron Sword",
        "tier": "trained",
        "workspace_required": "forge",
        "materials": [{"material_id": "iron_ingot", "quantity": 2, "tier_minimum": 1, "substitutable": False}],
        "tainted_materials": False,
        "output_item": "iron_sword",
        "crafting_dc": 12,
        "crafting_npc_id": "fixture_artisan",
        "duration_min_seconds": 900,
        "duration_max_seconds": 1800,
    }
    revoke_after(mutations.consume_player_materials, revocation)
    tx_db, tx_state = transaction_probe()
    with actor, pytest.raises(RuntimeError, match="stale generation"):
        await _start_crafting_project_impl(
            context,
            "iron_sword",
            db_mod=tx_db,
            queries_mod=queries,
            crafting_queries_mod=queries,
            mutations_mod=mutations,
            activity_mod=activity,
            recipes_mod=module(get_recipe=recipe, require_crafting_npc=None),
            materials_mod=module(
                get_materials_catalog={"iron_ingot": {"id": "iron_ingot", "category": "metal", "tier": 1}}
            ),
        )
    mutations.create_async_activity.assert_not_awaited()
    assert tx_state["rolled_back"]
    assert not tx_state["committed"]
    mutations.consume_player_materials.assert_awaited_once()
