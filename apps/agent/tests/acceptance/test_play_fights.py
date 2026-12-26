# proof-family: combat
"""Fight pairs and member facts read from the committed play ledger."""

import pytest
from acceptance.gnasher_harness import GnasherHarness
from acceptance.play_event_rows import ledger_rows, registered_ledger_session


@pytest.fixture
def mock_combat_agent_factory() -> None:
    return None


async def test_authored_fights_pair_by_combat_id(reset_db_pool) -> None:
    h = GnasherHarness()
    await h.prepare(companion=None)
    host = h.players[0]
    try:
        async with registered_ledger_session(h.pool, h.sd) as sid:
            starts, ends = [], []
            for outcome in ("fled", "defeat"):
                entered = await h.command("enter_mode", {"mode": "combat", "encounter_id": h.encounter_id})
                identity = {"combat_id": entered["combat_id"], "encounter_id": h.encounter_id}
                starts.append((sid, {**identity, "round": 1}))
                assert await ledger_rows(h.pool, host, "fight_start") == starts
                result = await h.command("end_combat", {"outcome": outcome})
                assert result["outcome"] == outcome
                ends.append((sid, {**identity, "rounds": 1, "outcome": outcome}))
                assert await ledger_rows(h.pool, host, "fight_end") == ends
            assert starts[0][1]["combat_id"] != starts[1][1]["combat_id"]
    finally:
        await h.close()
