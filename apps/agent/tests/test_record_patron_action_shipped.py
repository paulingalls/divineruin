import json
from datetime import datetime

import pytest
from test_record_patron_action import PRIOR, SeedFavor, invoke
from test_record_patron_action import seed_favor as seed_favor

import db_activity_queries
import event_types as E
from _gods_content import load_gods
from patron_favor import get_patron_tier

# Each authored Veythar favor action and its committed receipt.
pytestmark = pytest.mark.pack_acceptance

VEYTHAR = next(god for god in load_gods() if god["god_id"] == "veythar")
ACTIONS = VEYTHAR["favor_actions"]["positive"] + VEYTHAR["favor_actions"]["negative"]


def test_veythar_authors_eight_actions():
    assert len(ACTIONS) == 8


@pytest.mark.parametrize("row", ACTIONS, ids=lambda row: row["action"])
async def test_each_authored_action_persists_and_publishes_real_delta(dev_db_pool, seed_favor: SeedFavor, row):
    player_id = await seed_favor()
    response, published, recent = await invoke(player_id, row["action"])
    expected = max(0, min(10 + row["amount"], 100))
    stored = await db_activity_queries.get_divine_favor(player_id)
    assert stored is not None
    assert stored["level"] == expected
    journal = await dev_db_pool.fetchval("SELECT data->'patron_deeds' FROM players WHERE player_id=$1", player_id)
    assert json.loads(journal) == {row["action"]: "awarded"}
    assert response == {
        "action_id": row["action"],
        "amount_applied": expected - 10,
        "level": expected,
        "max": 100,
        "previous_tier": get_patron_tier({"patron": "veythar", "level": 10, "max": 100}),
        "tier": get_patron_tier(stored),
    }
    assert len(published) == 1
    event_type, payload, committed_level = published[0]
    assert event_type == E.DIVINE_FAVOR_CHANGED and committed_level == expected
    assert payload == {
        "new_level": expected,
        "previous_level": 10,
        "patron_id": "veythar",
        "last_whisper_level": 3,
        "amount": expected - 10,
        "requested_amount": row["amount"],
        "reason": f"Patron action '{row['action']}'",
        "max": 100,
        "player_id": player_id,
    }
    if row["amount"] > 0:
        assert datetime.fromisoformat(stored["last_served_at"]) > datetime.fromisoformat(PRIOR)
    else:
        assert stored["last_served_at"] == PRIOR
    assert recent == [f"Patron action '{row['action']}' (veythar): favor {expected - 10:+d}"]
