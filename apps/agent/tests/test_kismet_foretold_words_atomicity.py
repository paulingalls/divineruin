"""A database failure rolls back binding, disposition and conditions together."""

from unittest.mock import patch

import asyncpg
import pytest
from _kismet_fate_skills_fixtures import FATE, INSPIRED
from _kismet_fate_skills_fixtures import party as party
from _patron_engine_fixtures import configure
from _unbound_path_fixtures import row
from _unbound_path_fixtures import world as world
from sample_fixtures import published_payloads
from test_kismet_foretold_words import ATTEMPT, CLAUSE, FORETELL, NPC, follower, ledger

import db_relationship_queries
import kismet_foretold_words

# Requires the shipped kismet_foretold_words row.
pytestmark = pytest.mark.pack_acceptance


@pytest.mark.parametrize("held", [False, True])
async def test_settlement_rolls_back_every_write_and_retries(world, party, held) -> None:
    call, _ = party
    session = world.ctx.userdata
    await follower(world, fate=held)
    await configure(world, "kismet", "bard", conditions=INSPIRED)
    await call(0, "check", roll=FORETELL)
    pending = await ledger(world)
    clear = kismet_foretold_words.clear

    async def abort_after_clear(conn, *args) -> None:
        await clear(conn, *args)
        await conn.execute("SELECT 1 / 0")

    with world.rolls({20: [16, 16], 4: [1] if held else [1, 1]}):
        tool, arguments = "check", {"roll": ATTEMPT}
        if held:
            offer = (await call(0, tool, **arguments))["fate_offer"]
            choice = {"id": FATE, "offer_id": offer["offer_id"]}
            await call(0, "activate", **choice)
            tool, arguments = "activate", {**choice, "keep": "reroll"}
        with (
            patch.object(kismet_foretold_words, "clear", abort_after_clear),
            pytest.raises(asyncpg.DivisionByZeroError),
        ):
            await call(0, tool, **arguments)
        assert await ledger(world) == pending
        assert await db_relationship_queries.get_npc_disposition(NPC, world.ids[0]) == "neutral"
        assert (await row(world, 0))["conditions"] == INSPIRED
        assert not published_payloads(session.room)

        result = await call(0, tool, **arguments)

    assert (result["clause_id"], result["outcome"], result["new_disposition"]) == (CLAUSE, "success", "friendly")
    assert (await ledger(world))[0]["binding"] == "null"
    assert (await row(world, 0))["conditions"] == []
    assert [event["type"] for event in published_payloads(session.room)] == ["dice_roll", "disposition_changed"]
