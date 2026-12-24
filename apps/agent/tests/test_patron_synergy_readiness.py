"""A registered but pending clause cannot alter a live check."""

import json

from _patron_engine_fixtures import configure
from _unbound_path_fixtures import world as world

from check_tools import _check_impl
from patron_synergy import get_archetype_synergy


async def test_pending_registered_clause_retains_base(world, monkeypatch):
    patron = "fixture_wickwarden"
    await configure(world, patron, "bard")
    with world.rolls({20: 11}):
        active = json.loads(await _check_impl(world.ctx, "skill", skill="crafting", difficulty="moderate"))
        row = get_archetype_synergy("bard", patron)
        assert row is not None
        implementation = "kindra_common_bond_crafting"
        clause = next(clause for clause in row["clauses"] if clause.get("implementation_id") == implementation)
        assert active["crafting_synergy"] == {"id": implementation, "name": row["name"], "bonus": 1}
        assert active["total"] == 12

        monkeypatch.setitem(clause, "status", "pending")
        pending = json.loads(await _check_impl(world.ctx, "skill", skill="crafting", difficulty="moderate"))
        assert "crafting_synergy" not in pending
        assert pending["total"] == 11
