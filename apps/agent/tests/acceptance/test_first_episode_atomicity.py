# proof-family: sessions
"""The episode receipt serializes grants and rolls back with its enclosing fight."""

import asyncio
import json
from unittest.mock import patch

import pytest
from acceptance.first_episode_settlement_harness import assert_settled, rider_state
from acceptance.first_episode_settlement_harness import fragment_player as fragment_player
from livekit.agents.llm import ToolError
from sample_fixtures import make_context, make_mock_room, published_payloads

import db
import db_queries
import db_quest_queries
import event_triggers
from combat_end import end_combat
from mode_tools import enter_mode

# Exercises once-only fragment and Greyvale quest settlement.
pytestmark = pytest.mark.pack_acceptance


async def test_episode_rolls_back_with_combat_and_can_retry(fragment_player):
    ctx = await fragment_player()
    sd = ctx.userdata
    before = (list(sd.session_quests_progressed), list(sd.recent_events), published_payloads(sd.room))
    settle = event_triggers.settle

    async def abort_after_settlement(*args, **kwargs):
        await settle(*args, **kwargs)
        if args[1] == "fight_ended":
            conn = kwargs["conn"]
            assert await conn.fetchval(
                "SELECT closed FROM public.scene_state WHERE player_id=$1 AND scene_id='scene_rider_arrival'",
                sd.player_id,
            )
            assert await conn.fetchval(
                "SELECT 1 FROM public.event_occurrences WHERE player_id=$1 AND event_id='rider_aftermath'", sd.player_id
            )
            assert await db_quest_queries.get_player_quest(sd.player_id, "greyvale_anomaly", conn=conn)
            assert await conn.fetchval(
                "SELECT 1 FROM player_inventory WHERE player_id=$1 AND item_id='greyvale_veil_fragment'", sd.player_id
            )
            raise RuntimeError("abort after episode writes")

    with patch("event_triggers.settle", side_effect=abort_after_settlement):
        with pytest.raises(RuntimeError, match="abort after episode writes"):
            await end_combat(ctx, "fled")
    assert not (await rider_state(sd.player_id)).closed
    assert await db_quest_queries.get_player_quest(sd.player_id, "greyvale_anomaly") is None
    assert not any(row["id"] == "greyvale_veil_fragment" for row in await db_queries.get_player_inventory(sd.player_id))
    assert before == (sd.session_quests_progressed, list(sd.recent_events), published_payloads(sd.room))
    assert sd.combat_state is not None
    await end_combat(ctx, "fled")
    await assert_settled(ctx)


async def test_two_sessions_settle_the_saved_episode_once(fragment_player):
    first = await fragment_player()
    second = make_context(
        first.userdata.player_id,
        location_id="accord_guild_infirmary",
        room=make_mock_room(),
        companion_id="companion_lira",
    )
    await enter_mode(second, "combat", "fragment_shade", "Concurrent session")
    async with asyncio.timeout(10):
        results = await asyncio.gather(end_combat(first, "fled"), end_combat(second, "fled"))
    assert sum("authored_events" in json.loads(receipt) for _, receipt in results) == 1
    await assert_settled(first if first.userdata.session_quests_progressed else second)
    assert sum(bool(ctx.userdata.session_quests_progressed) for ctx in (first, second)) == 1


async def test_rider_ignores_timing_but_refuses_a_retired_quest(fragment_player):
    ctx = await fragment_player()
    sd = ctx.userdata
    player = sd.primary_player_id
    quest_id = "greyvale_anomaly"
    pool = await db.get_pool()
    original = await pool.fetchval("SELECT data FROM quests WHERE id=$1", quest_id)
    await pool.execute(
        """UPDATE quests SET data=data || '{"retired": {}, "prerequisite": {"level_at_least": 15}}'::jsonb
        WHERE id=$1""",
        quest_id,
    )
    try:
        before = published_payloads(sd.room)
        with pytest.raises(ToolError, match="Quest 'greyvale_anomaly' is retired"):
            await end_combat(ctx, "fled")
        assert not (await rider_state(player)).closed
        assert await db_quest_queries.get_player_quest(player, quest_id) is None
        assert not any(row["id"] == "greyvale_veil_fragment" for row in await db_queries.get_player_inventory(player))
        assert sd.combat_state is not None
        assert published_payloads(sd.room) == before

        await pool.execute("UPDATE quests SET data=data - 'retired' WHERE id=$1", quest_id)
        await end_combat(ctx, "fled")
        await assert_settled(ctx)
    finally:
        await pool.execute("UPDATE quests SET data=$2::jsonb WHERE id=$1", quest_id, original)


async def test_retired_quest_lets_its_holder_finish_but_never_reaches_a_guest(fragment_player, monkeypatch):
    from acceptance._gate_party import connect_gate_party
    from quest_fixtures import stored_quest_progress

    from db_mutations import set_player_quest

    quest_id = "greyvale_anomaly"
    host = await fragment_player(fight=False)
    guest = await fragment_player(receipt=None, fight=False)
    host_id, guest_id = host.userdata.primary_player_id, guest.userdata.primary_player_id
    await set_player_quest(host_id, quest_id, await stored_quest_progress(quest_id, 0))
    lifecycle, participant = await connect_gate_party(host.userdata, host_id, guest_id, monkeypatch)
    await enter_mode(host, "combat", "fragment_shade", "The oilcloth bundle")
    pool = await db.get_pool()
    original = await pool.fetchval("SELECT data FROM quests WHERE id=$1", quest_id)
    await pool.execute("UPDATE quests SET data=data || '{\"retired\": {}}'::jsonb WHERE id=$1", quest_id)
    try:
        await end_combat(host, "fled")
    finally:
        await pool.execute("UPDATE quests SET data=$2::jsonb WHERE id=$1", quest_id, original)
        lifecycle._on_disconnected(participant)
    for pid in (host_id, guest_id):
        assert (await rider_state(pid)).closed
        assert any(row["id"] == "greyvale_veil_fragment" for row in await db_queries.get_player_inventory(pid))
    assert await db_quest_queries.get_player_quest(guest_id, quest_id) is None
