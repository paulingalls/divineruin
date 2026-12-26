# proof-family: inventory-crafting
"""Ledger rejection rolls craft collection back on both surfaces."""

from types import SimpleNamespace

import asyncpg
import pytest
from acceptance._crafted_decision_fixtures import bench as bench
from acceptance._crafted_decision_fixtures import dev_db_pool as dev_db_pool
from acceptance._crafted_decision_fixtures import http, packets, resolve_club, state, voice
from acceptance._crafted_decision_fixtures import world as world
from acceptance.play_event_rows import ledger_rows
from acceptance.test_common_bond_crafting import setup
from acceptance.test_crafted_sale_guards import crafting_server as crafting_server


@pytest.mark.parametrize("surface", ["voice", "http"])
async def test_refused_ledger_write_does_not_collect_craft(bench: SimpleNamespace, crafting_server, surface: str):
    await setup(bench, "none", "artificer", trained=True)
    player = bench.ids[0]
    activity = await resolve_club(bench)
    before = await state(bench, activity)
    prior_events = await ledger_rows(bench.pool, player, "gold")
    sent = packets(bench)
    diagnostic = "injected craft ledger refusal"
    server, log = crafting_server

    await bench.pool.execute("""
        CREATE FUNCTION reject_craft_ledger() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE check_violation USING MESSAGE = 'injected craft ledger refusal';
        END $$;
        CREATE TRIGGER reject_craft_ledger BEFORE INSERT ON play_events FOR EACH ROW
        WHEN (NEW.kind = 'gold' AND NEW.data->>'source' = 'crafting')
        EXECUTE FUNCTION reject_craft_ledger();
    """)
    try:
        if surface == "voice":
            with pytest.raises(asyncpg.CheckViolationError, match=diagnostic):
                await voice(bench, activity, "sell")
        else:
            response = await http(server, player, activity, "sell")
            assert response.status_code == 500
            assert diagnostic in "\n".join(log)
        assert await state(bench, activity) == before
        assert await ledger_rows(bench.pool, player, "gold") == prior_events
        assert packets(bench) == sent
    finally:
        await bench.pool.execute("DROP TRIGGER reject_craft_ledger ON play_events; DROP FUNCTION reject_craft_ledger()")

    if surface == "voice":
        assert (await voice(bench, activity, "sell"))["status"] == "collected"
    else:
        assert (await http(server, player, activity, "sell")).status_code == 200
    assert len(await ledger_rows(bench.pool, player, "gold")) == len(prior_events) + 1
