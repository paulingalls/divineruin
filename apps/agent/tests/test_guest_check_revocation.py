from unittest.mock import AsyncMock, MagicMock

import pytest
from sample_fixtures import FixedRng, make_db_mod
from test_guest_checks import NODE, actors, bind, fixed_roll, setup
from test_guest_checks import skill_transaction_seams as skill_transaction_seams

from check_discovery import _check_discover_impl
from check_tools import _check_save_impl, _check_skill_impl
from conditions import apply_condition
from gathering_tools import _check_gather_impl
from social_tools import _check_social_impl

WRITES = (
    "update_skill_advancement",
    "clear_narrative_moment",
    "remove_player_conditions",
    "set_npc_disposition",
    "set_player_flag",
    "mark_node_discovered",
    "deplete_node_quantity",
    "add_inventory_item",
)
STALE_CASES = [
    ("skill", 15, "inspired", "get_player", ["update_skill_advancement", "remove_player_conditions"]),
    ("skill", 15, None, "get_player", ["update_skill_advancement"]),
    ("save", 15, "inspired", "get_player", ["remove_player_conditions"]),
    ("social", 19, "inspired", "get_player", ["set_npc_disposition", "remove_player_conditions"]),
    ("social", 19, None, "get_player", ["set_npc_disposition"]),
    ("social", 1, "inspired", "get_player", ["remove_player_conditions"]),
    ("discover", 15, "inspired", "get_player", ["set_player_flag", "remove_player_conditions"]),
    ("discover", 15, None, "get_player", ["set_player_flag"]),
    ("discover", 1, "inspired", "get_player", ["remove_player_conditions"]),
    ("gather", 19, "inspired", "get_player", ["mark_node_discovered"]),
    ("gather", 19, "inspired", "mark_node_discovered", ["deplete_node_quantity"]),
    ("gather", 19, "inspired", "deplete_node_quantity", ["add_inventory_item"]),
    ("gather", 19, "inspired", "add_inventory_item", ["remove_player_conditions"]),
]


def call_check(mode, d20, ctx, queries, db_writes):
    content = MagicMock(
        get_item=AsyncMock(return_value=None),
        get_location=AsyncMock(
            return_value={
                "region": "fixture_isle",
                "resource_table": {"common": ["herb"], "uncommon": ["root"], "rare": ["star"]},
                "hidden_elements": [{"id": "secret", "discover_skill": "perception", "dc": 19}],
            }
        ),
        get_npc=AsyncMock(return_value={"name": "Merchant", "default_disposition": "neutral"}),
        # A star node makes the rich find one material id, so the grant is a single write and the
        # consume guard, not the grant loop's next guard, is the one after it.
        get_gathering_nodes_at_location=AsyncMock(return_value=[dict(NODE, resource_type="star")]),
        get_material_definition=AsyncMock(side_effect=lambda material_id: {"name": material_id.title()}),
    )
    db_mod, _ = make_db_mod()
    io = dict(queries=queries, mutations=db_writes, conditions_mutations=db_writes)
    if mode == "skill":
        return _check_skill_impl(ctx, "athletics", "moderate", "climb", db_mod=db_mod, **io)
    if mode == "save":
        return _check_save_impl(ctx, "wisdom", 12, "fear", queries=queries, conditions_mutations=db_writes)
    if mode == "social":
        return _check_social_impl(
            ctx,
            "merchant",
            "persuasion",
            "easy",
            content=content,
            db_mod=db_mod,
            rng=FixedRng(d20),
            relationship_queries=queries,
            **io,
        )
    if mode == "discover":
        return _check_discover_impl(
            ctx,
            "perception",
            "wall",
            content=content,
            db_mod=db_mod,
            quest_queries=queries,
            relationship_queries=queries,
            **io,
        )
    return _check_gather_impl(
        ctx, "", content=content, db_mod=db_mod, gather_mutations=db_writes, rng=FixedRng(d20), **io
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(("mode", "d20", "condition", "revoke_on", "blocked"), STALE_CASES)
async def test_stale_guest_generation_blocks_every_later_write(mode, d20, condition, revoke_on, blocked):
    rows = actors()
    if condition:
        rows["player_2"]["conditions"] = apply_condition([], condition)
    ctx, queries = setup(rows)
    queries.get_single_skill_advancement = AsyncMock(
        return_value={"tier": "expert", "use_counter": 2, "narrative_moment_ready": False}
    )
    queries.get_npcs_at_location = AsyncMock(return_value=[{"id": "merchant"}])
    queries.get_npc_disposition = AsyncMock(return_value="neutral")
    writes = {name: AsyncMock() for name in WRITES}
    live = True

    def validate(_pid, _gen):
        if not live:
            raise RuntimeError("stale actor generation")

    trigger = {"get_player": queries.get_player, **writes}[revoke_on]
    inner = trigger.side_effect

    def revoke(*args, **kwargs):
        nonlocal live
        live = False
        return inner(*args, **kwargs) if inner else None

    trigger.side_effect = revoke
    with bind(ctx, validate), fixed_roll(d20), pytest.raises(RuntimeError, match="stale"):
        await call_check(mode, d20, ctx, queries, MagicMock(**writes))
    for name in blocked:
        writes[name].assert_not_awaited()
