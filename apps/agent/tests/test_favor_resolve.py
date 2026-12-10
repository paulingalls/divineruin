import json
from datetime import UTC, datetime
from uuid import uuid4

import pytest

import db_activity_queries
import event_types as E
from progression_tools import _award_divine_favor_core


@pytest.mark.parametrize(
    "level, amount, expected, delta, refresh",
    [(95, 10, 100, 5, True), (100, 5, 100, 0, False), (10, -3, 7, -3, False), (2, -5, 0, -2, False)],
)
async def test_resolve_persists_real_delta_and_only_refreshes_on_gain(
    dev_db_pool, level, amount, expected, delta, refresh
):
    prior = "2026-09-01T00:00:00+00:00"
    player = f"favor_{uuid4().hex}"
    favor = {"patron": "kaelen", "level": level, "max": 100, "last_whisper_level": 4, "last_served_at": prior}
    await dev_db_pool.execute(
        "INSERT INTO players (player_id, data) VALUES ($1, $2::jsonb)",
        player,
        json.dumps({"divine_favor": favor}),
    )
    try:
        pending = []
        before = datetime.now(UTC)
        async with dev_db_pool.acquire() as conn, conn.transaction():
            grant = await _award_divine_favor_core(player, amount, "test", conn=conn, pending_events=pending)
        after = datetime.now(UTC)
        saved = await db_activity_queries.get_divine_favor(player, conn=dev_db_pool)
        assert grant is not None and grant.new_level == expected
        assert saved is not None and saved["level"] == expected
        if refresh:
            assert before <= datetime.fromisoformat(saved["last_served_at"]) <= after
        else:
            assert saved["last_served_at"] == prior
    finally:
        await dev_db_pool.execute("DELETE FROM players WHERE player_id=$1", player)

    assert pending[0][0] == E.DIVINE_FAVOR_CHANGED
    payload = pending[0][1]
    assert set(payload) == {
        "new_level",
        "previous_level",
        "patron_id",
        "last_whisper_level",
        "amount",
        "requested_amount",
        "reason",
        "max",
        "player_id",
    }
    assert payload["requested_amount"] == amount
    assert payload["amount"] == delta
    assert payload["new_level"] == expected
