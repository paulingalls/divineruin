"""Shipped content coverage for wild shape guards."""

from unittest.mock import AsyncMock

import asyncpg
import pytest
from acceptance.mawling_harness import MawlingHarness
from acceptance.test_wild_shape import (
    ABILITY,
    SPELL,
    declare,
    enter,
    prepare,
    updates,
)
from acceptance.test_wild_shape import mock_combat_agent_factory as mock_combat_agent_factory
from acceptance.test_wild_shape import (
    walk as walk,
)
from acceptance.test_wild_shape_guards import follow_thyra

import db_mutations
import db_queries

pytestmark = pytest.mark.pack_acceptance


@pytest.mark.parametrize("archetype", ["druid", "warden"])
async def test_failed_save_rolls_back_form_costs_and_thyras_grant(
    walk: MawlingHarness, monkeypatch: pytest.MonkeyPatch, archetype: str
) -> None:
    pid = await prepare(walk, archetype)
    await follow_thyra(walk, pid)
    await enter(walk)
    await declare(walk, ABILITY if archetype == "druid" else SPELL, "grey_wolf")
    before, events = await walk.snapshot(), updates(walk)
    pools_at_save = []

    async def fail_save(_combat_id: str, row: dict, *, conn: asyncpg.Connection) -> None:
        actor = next(p for p in row["participants"] if p["id"] == pid)
        player = await db_queries.get_player(pid, conn=conn)
        assert player is not None
        pools_at_save.append((actor["temp_hp"], player["temp_hp"]))
        raise RuntimeError("wild shape save fault")

    failure = AsyncMock(side_effect=fail_save)
    with monkeypatch.context() as patch:
        patch.setattr(db_mutations, "save_combat_state", failure)
        assert "internal error" in await walk.command("resolve_phase", {}, error=True)
    failure.assert_awaited_once()
    assert pools_at_save == [(5, 5)]
    assert await walk.snapshot() == before
    assert updates(walk) == events
    await walk.drain()
    row = await db_queries.get_player(pid)
    assert row is not None
    assert (row["focus"]["current"], row["stamina"]["current"]) == (0, 0)
    saved = (await walk.reload()).get_participant(pid)
    assert saved is not None and saved.wild_shape is not None
    assert saved.wild_shape["form_id"] == "grey_wolf"
    assert row["temp_hp"] == saved.temp_hp == 5
    original = next(p for p in before[0]["participants"] if p["id"] == pid)
    assert saved.wild_shape["original_action_pool"] == original["action_pool"]
    assert [action["name"] for action in saved.action_pool] == ["Bite"]
