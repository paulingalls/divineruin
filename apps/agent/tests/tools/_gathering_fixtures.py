"""Gathering tool calls with deterministic rolls and in-memory queries."""

import json
from unittest.mock import AsyncMock, MagicMock

from inventory_snapshot_fixture import snapshot_query
from pack_files import selected_combat_world, wilds_location
from sample_fixtures import FixedRng, mock_txn

from gathering_tools import _check_gather_impl
from tools._helpers import SAMPLE_PLAYER

_WILDERNESS_ID = wilds_location()
_DUNGEON_ID = selected_combat_world("fixture_cave", "greyvale_ruins_entrance")
_REGION = selected_combat_world("fixture_isle", "greyvale")

_WILDERNESS = {
    "id": _WILDERNESS_ID,
    "region": _REGION,
    "resource_table": {
        "common": ["medicinal_herb", "oak_wood"],
        "uncommon": ["iron_ore"],
        "rare": [],
    },
}
_DUNGEON = {"id": _DUNGEON_ID, "region": _REGION}  # no resource_table
_NODE = {
    "id": "n1",
    "location_id": _WILDERNESS_ID,
    "node_type": "herb_garden",
    "resource_type": "sageroot",
    "quantity": 3,
    "discovered": False,
    "respawn_days": 2,
}


def _gather_mocks(player=SAMPLE_PLAYER, location=_WILDERNESS, nodes=None):
    queries = MagicMock()
    queries.get_player_inventory = AsyncMock(return_value=[])
    queries.get_inventory_snapshot = snapshot_query([])
    queries.get_player = AsyncMock(return_value=player)
    mutations = MagicMock()
    mutations.add_inventory_item = AsyncMock()
    content = MagicMock()
    content.get_location = AsyncMock(return_value=location)
    content.get_gathering_nodes_at_location = AsyncMock(return_value=list(nodes or []))
    content.get_material_definition = AsyncMock(
        side_effect=lambda material_id: {"name": material_id.replace("_", " ").title()}
    )
    gather_mutations = MagicMock()
    gather_mutations.mark_node_discovered = AsyncMock()
    gather_mutations.deplete_node_quantity = AsyncMock()
    db_mod = MagicMock()
    db_mod.transaction = lambda: mock_txn(MagicMock())
    return queries, mutations, content, gather_mutations, db_mod


async def _run(ctx, mocks, *, material_type="", rng_val=11):
    queries, mutations, content, gather_mutations, db_mod = mocks
    return json.loads(
        await _check_gather_impl(
            ctx,
            material_type,
            queries=queries,
            mutations=mutations,
            content=content,
            gather_mutations=gather_mutations,
            db_mod=db_mod,
            rng=FixedRng(rng_val),
        )
    )
