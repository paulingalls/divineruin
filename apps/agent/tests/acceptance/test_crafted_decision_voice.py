# proof-family: inventory-crafting
"""Craft collection through the registered DM tool and the authenticated app route."""

import asyncio
import json
import os
from contextlib import suppress
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import asyncpg
import pytest
from _kismet_fate_fixtures import game_tools
from acceptance._crafted_decision_fixtures import (
    CLUB,
    KEEP,
    SELL,
    craft,
    gold,
    http,
    insert_item,
    packets,
    resolve_club,
    saved,
    state,
    voice,
)
from acceptance._crafted_decision_fixtures import (
    bench as bench,
)
from acceptance._crafted_decision_fixtures import (
    crafting_server as crafting_server,
)
from acceptance._crafted_decision_fixtures import (
    dev_db_pool as dev_db_pool,
)
from acceptance._crafted_decision_fixtures import (
    world as world,
)
from acceptance.merchant_harness import catalog_override
from acceptance.play_event_rows import ledger_rows
from acceptance.test_common_bond_crafting import setup
from livekit.agents import AgentSession
from livekit.agents.llm import FunctionTool, ToolError
from test_kindra_gift import _live_party

import db
import db_activity_queries
import db_queries
import event_types as E
import pricing_queries
import session_ledger
from background_process import BackgroundProcess
from exploration_agent import ExplorationAgent
from session_lifetime import SessionLifetime
from session_versions import SessionVersions

OPTIONS = {
    "boast": "Show off the craftsmanship",
    "rework": "Try to improve it (risk breaking)",
    "retry": "Salvage your resolve and try again later",
    "abandon": "Walk away from the forge",
}
SALE_CASES = Path(__file__).resolve().parents[4] / "packages/shared/fixtures/sale-price-cases.json"


@pytest.mark.parametrize("guest", [False, True], ids=["worker", "guest"])
async def test_keep_from_worker_success(bench: SimpleNamespace, guest: bool) -> None:
    session = bench.ctx.userdata
    owner = bench.ids[int(guest)]
    if guest:
        activity = await craft(bench, owner=1)
    else:
        await setup(bench, "none", "artificer", trained=True)
        activity = await resolve_club(bench)
    await bench.pool.executemany(
        "INSERT INTO player_inventory (player_id,item_id,tainted,data) VALUES ($1,$2,$3,$4)",
        [
            (owner, CLUB, False, '{"quantity":2,"equipped":true,"current_hits":7}'),
            (owner, CLUB, True, '{"quantity":4,"equipped":false}'),
        ],
    )
    other_index = 1 - int(guest)
    other = bench.ids[other_index]
    other_activity = await craft(bench, owner=other_index)
    other_before = (
        await saved(bench, other_activity),
        await db_queries.get_inventory_snapshot(other),
        await gold(bench, other),
    )
    before = await saved(bench, activity)
    inventory_before = await db_queries.get_inventory_snapshot(owner)
    balance = await gold(bench, owner)

    async def observe(data: bytes, **_kwargs: object) -> None:
        assert await saved(bench, activity) == {**before, "status": "collected", "decision": "keep"}
        inventory = await db_queries.get_inventory_snapshot(owner)
        assert json.loads(data) == {"type": E.INVENTORY_UPDATED, **inventory}
        assert int(inventory["inventory_revision"]) == int(inventory_before["inventory_revision"]) + 1
        clean, tainted = inventory["inventory"]
        assert clean["slot_info"] == {"quantity": 3, "equipped": True, "current_hits": 7}
        assert tainted == inventory_before["inventory"][1]

    transport = session.room.local_participant.publish_data
    transport.reset_mock(side_effect=True)
    transport.side_effect = observe
    with session._bind_authenticated_actor(owner, 1, lambda *_: None):
        receipt = await voice(bench, activity, "keep")
    assert receipt == {"id": activity, "status": "collected", "decision": "keep", "item_id": CLUB}
    assert [p["type"] for p in packets(bench)] == [E.INVENTORY_UPDATED]
    assert await gold(bench, owner) == balance
    assert (
        await saved(bench, other_activity),
        await db_queries.get_inventory_snapshot(other),
        await gold(bench, other),
    ) == other_before


@pytest.mark.parametrize(("case_id", "proceeds_gold"), [("crafted", 1), ("crafted_fractional_gold", 8.1)])
async def test_sell_matches_http_and_shared_case(
    bench: SimpleNamespace, crafting_server: dict, case_id: str, proceeds_gold: float
) -> None:
    case = next(row for row in json.loads(SALE_CASES.read_text()) if row["id"] == case_id and "item" in row)
    owner = bench.ids[0]
    await setup(bench, "none", "artificer", trained=True)
    async with catalog_override(CLUB, **case["item"]):
        prior_events = await ledger_rows(bench.pool, owner, "gold")
        voice_id = await resolve_club(bench)
        app_id = await resolve_club(bench)
        assert await ledger_rows(bench.pool, owner, "gold") == prior_events
        session = bench.ctx.userdata
        session_id = f"{session.session_id}-{case_id}"
        await session_ledger.register(bench.pool, session_id, owner, SessionVersions(None, "dev"))
        session.lifetime = SessionLifetime(bench.pool, session_id)
        before = await saved(bench, voice_id)
        app_before = await saved(bench, app_id)
        await bench.pool.execute(
            """UPDATE players SET data=data || '{"gold":12,"unrelated":"preserve me"}' WHERE player_id=ANY($1)""",
            bench.ids,
        )
        inventories = [await db_queries.get_inventory_snapshot(player) for player in bench.ids]
        expected = {"price_sp": case["expected"]["price_sp"], "gold": proceeds_gold}
        proceeds = {key: before["outcome"].get(key) for key in expected}
        assert proceeds == expected
        assert {key: app_before["outcome"].get(key) for key in expected} == expected

        async def observe(data: bytes, **_kwargs: object) -> None:
            assert await saved(bench, voice_id) == {**before, "status": "collected", "decision": "sell"}
            assert await gold(bench, owner) == pytest.approx(12 + proceeds_gold)
            assert json.loads(data) == {
                "type": E.CURRENCY_GAINED,
                "player_id": owner,
                "currency": "gold",
                "source": "crafting",
                "amount": proceeds_gold,
                "new_balance": 12 + proceeds_gold,
            }

        sent = packets(bench)
        bench.ctx.userdata.room.local_participant.publish_data.side_effect = observe
        original = await bench.pool.fetchval("SELECT data FROM pricing WHERE id='economy'")
        redis = await db.get_redis()
        cache_key = os.environ.get("CONTENT_CACHE_PREFIX", "") + "pricing:economy"
        try:
            await bench.pool.execute(
                """UPDATE pricing SET data=data || '{"crafted_sale_rate":0.6,"silver_per_gold":20}'
                   WHERE id='economy'"""
            )
            await redis.delete(cache_key)
            pricing = await pricing_queries.get_economy_pricing()
            assert (pricing["crafted_sale_rate"], pricing["silver_per_gold"]) == (0.6, 20)

            receipt = await voice(bench, voice_id, "sell")
            assert receipt == {"id": voice_id, "status": "collected", "decision": "sell", "proceeds": proceeds}
            assert await gold(bench, owner) == pytest.approx(12 + proceeds_gold)
            response = await http(crafting_server, owner, app_id, "sell")
            assert response.status_code == 200, response.text
            assert response.json() == {**receipt, "id": app_id}
            assert await gold(bench, owner) == pytest.approx(12 + 2 * proceeds_gold)
            assert (await saved(bench, app_id)) == {**app_before, "status": "collected", "decision": "sell"}
        finally:
            await bench.pool.execute("UPDATE pricing SET data=$1 WHERE id='economy'", original)
            await redis.delete(cache_key)
            session.lifetime = None
            await session_ledger.close(bench.pool, session_id, "job_shutdown")
        amount = Decimal(str(proceeds_gold))
        assert (await ledger_rows(bench.pool, owner, "gold"))[len(prior_events) :] == [
            (session_id, {"source": "crafting", "amount": amount, "balance": 12 + amount}),
            (None, {"source": "crafting", "amount": amount, "balance": 12 + 2 * amount}),
        ]
        for player, inventory in zip(bench.ids, inventories, strict=True):
            assert await db_queries.get_inventory_snapshot(player) == inventory
            assert (
                await bench.pool.fetchval("SELECT data->>'unrelated' FROM players WHERE player_id=$1", player)
                == "preserve me"
            )
        assert await gold(bench, bench.ids[1]) == 12
        assert [packet["type"] for packet in packets(bench)[len(sent) :]] == [E.CURRENCY_GAINED]


async def assert_refusal(
    bench: SimpleNamespace, activity: str, decision: str | None, message: str, error_type: type[Exception] = ToolError
) -> None:
    before = await state(bench, activity)
    error: Exception | None = None
    try:
        await voice(bench, activity, decision)
    except error_type as exc:
        error = exc
    assert await state(bench, activity) == before, "Refused craft changed persisted rows"
    assert not packets(bench)
    assert error is not None and message in str(error)


@pytest.mark.parametrize(
    ("excluded", "decision", "message"),
    [
        ("unknown", "keep", "Activity not found"),
        ("owner", "keep", "Activity not found"),
        ("in_progress", "keep", "not resolved"),
        ("resolving", "keep", "not resolved"),
        ("unoffered", "sell", "not offered"),
        ("kind", "collect", "not a crafting activity"),
        ("missing", None, "requires decision"),
        ("empty", "", "requires decision"),
    ],
)
async def test_refused_crafting_decision(
    bench: SimpleNamespace, excluded: str, decision: str | None, message: str
) -> None:
    owner = int(excluded == "owner")
    activity = await craft(
        bench,
        owner=owner,
        status=excluded if excluded in {"in_progress", "resolving"} else "resolved",
        kind="purification" if excluded == "kind" else "crafting",
        options=(KEEP,) if excluded == "unoffered" else (KEEP, SELL),
    )
    await assert_refusal(bench, "missing_craft" if excluded == "unknown" else activity, decision, message)
    if excluded in {"in_progress", "resolving", "kind"}:
        await bench.pool.execute("DELETE FROM async_activities WHERE id=$1", activity)
        activity = await craft(bench, owner=owner)
    player = bench.ids[owner]
    with bench.ctx.userdata._bind_authenticated_actor(player, 1, lambda *_: None):
        assert (await voice(bench, activity, "keep"))["decision"] == "keep"
    inventory = await db_queries.get_inventory_snapshot(player)
    assert inventory["inventory"][0]["slot_info"]["quantity"] == 1


async def test_missing_catalog_output_cannot_be_granted(bench: SimpleNamespace) -> None:
    item = await insert_item(bench, {})
    activity = await craft(bench, item=item)
    await bench.pool.execute("DELETE FROM items WHERE id=$1", item)
    await assert_refusal(bench, activity, "keep", "has no crafted item", ValueError)


async def test_actor_revoked_after_lock_cannot_collect(bench: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
    owner = bench.ids[1]
    activity = await craft(bench, owner=1)
    session = bench.ctx.userdata
    lifecycle = _live_party(session, owner)
    fetch_activity = db_activity_queries.get_activity

    async def revoke_after_read(activity_id: str, *, conn: asyncpg.Connection, **kwargs: bool) -> dict | None:
        row = await fetch_activity(activity_id, conn=conn, **kwargs)
        lifecycle.mark_departed(owner)
        return row

    try:
        generation = await lifecycle.authorize(owner)
        assert generation is not None
        with session._bind_authenticated_actor(owner, generation, lifecycle.require_authorized):
            monkeypatch.setattr(db_activity_queries, "get_activity", revoke_after_read)
            await assert_refusal(bench, activity, "keep", "is stale", RuntimeError)
    finally:
        await lifecycle.aclose()


@pytest.mark.parametrize("choice", list(OPTIONS))
async def test_other_offered_choices_collect_only(bench: SimpleNamespace, choice: str) -> None:
    item = None if choice in {"retry", "abandon"} else CLUB
    activity = await craft(bench, item=item, options=({"id": choice, "label": OPTIONS[choice]},))
    before = await saved(bench, activity)
    _, players, stacks = await state(bench, activity)
    assert await voice(bench, activity, choice) == {"id": activity, "status": "collected", "decision": choice}
    assert await saved(bench, activity) == {**before, "status": "collected", "decision": choice}
    assert (await state(bench, activity))[1:] == (players, stacks)
    assert not packets(bench)


@pytest.mark.parametrize("first", ["http", "voice"])
async def test_sequential_surface_replay(bench: SimpleNamespace, crafting_server: dict, first: str) -> None:
    player = bench.ids[0]
    if first == "http":
        activity = await craft(bench)
        response = await http(crafting_server, player, activity, "keep")
        assert response.status_code == 200, response.text
        assert response.json()["decision"] == "keep"
        await assert_refusal(bench, activity, "sell", "not resolved")
        assert (await db_queries.get_inventory_snapshot(player))["inventory"][0]["slot_info"]["quantity"] == 1
        assert await gold(bench, player) == 0
    else:
        await setup(bench, "none", "artificer", trained=True)
        activity = await resolve_club(bench)
        receipt = await voice(bench, activity, "sell")
        assert receipt["proceeds"]["gold"] > 0
        before, sent = await state(bench, activity), packets(bench)
        response = await http(crafting_server, player, activity, "keep")
        assert response.status_code == 400 and response.json()["error"] == "Activity is not resolved yet"
        assert await state(bench, activity) == before
        assert packets(bench) == sent


async def test_http_voice_contention(
    bench: SimpleNamespace, crafting_server: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    activity = await craft(bench)
    owner = bench.ids[0]
    read = asyncio.Event()
    release = asyncio.Event()
    fetch_activity = db_activity_queries.get_activity
    backend_pid = None

    async def pause_after_read(activity_id: str, *, conn: asyncpg.Connection, **kwargs: bool) -> dict | None:
        nonlocal backend_pid
        row = await fetch_activity(activity_id, conn=conn, **kwargs)
        backend_pid = conn.get_server_pid()
        read.set()
        await release.wait()
        return row

    with monkeypatch.context() as patch:
        patch.setattr(db_activity_queries, "get_activity", pause_after_read)
        voice_turn = asyncio.create_task(voice(bench, activity, "keep"))
        waiting = asyncio.create_task(read.wait())
        app_turn = None
        try:
            async with asyncio.timeout(8):
                await asyncio.wait([voice_turn, waiting], return_when=asyncio.FIRST_COMPLETED)
                if voice_turn.done():
                    await voice_turn
                app_turn = asyncio.create_task(http(crafting_server, owner, activity, "sell"))
                while not app_turn.done():
                    blocked = await bench.pool.fetchval(
                        """SELECT EXISTS (SELECT 1 FROM pg_stat_activity
                           WHERE $1::int = ANY(pg_blocking_pids(pid))
                           AND query LIKE '%async_activities%FOR UPDATE%')""",
                        backend_pid,
                    )
                    if blocked:
                        break
                release.set()
                receipt, response = await asyncio.gather(voice_turn, app_turn)
        finally:
            release.set()
            for task in (waiting, voice_turn, app_turn):
                if task is not None and not task.done():
                    task.cancel()
                    with suppress(asyncio.CancelledError):
                        await task

    row = await saved(bench, activity)
    inventory = await db_queries.get_inventory_snapshot(owner)
    assert (row["status"], row["decision"], await gold(bench, owner)) == ("collected", "keep", 0)
    assert inventory["inventory"][0]["slot_info"]["quantity"] == 1
    assert receipt["decision"] == "keep"
    assert response.status_code == 400 and response.json()["error"] == "Activity is not resolved yet"
    assert [p["type"] for p in packets(bench)] == [E.INVENTORY_UPDATED]


async def test_resolved_craft_reaches_warm_instructions(bench: SimpleNamespace) -> None:
    session = bench.ctx.userdata
    await bench.pool.execute(
        """UPDATE players SET data=data || jsonb_build_object('name', player_id, 'hp', '{"current":20,"max":20}'::jsonb)
           WHERE player_id=ANY($1)""",
        bench.ids,
    )
    success = await craft(bench)
    keep_only = await craft(bench, options=(KEEP,))
    failure = await craft(bench, item=None, options=tuple({"id": c, "label": OPTIONS[c]} for c in ("retry", "abandon")))
    guest_craft = await craft(bench, owner=1)
    excluded = [
        await craft(bench, status="collected"),
        await craft(bench, kind="purification"),
        guest_craft,
        await craft(bench, options=()),
        await craft(bench, status="in_progress"),
    ]
    live_session = AgentSession(userdata=session)
    exploration = ExplorationAgent(initial_location=session.location_id)
    live_session.update_agent(exploration)
    background = session.background = BackgroundProcess(live_session, session)
    assert await background._rebuild_warm_layer()
    exploration_prompt = exploration.instructions
    assert isinstance(exploration_prompt, str)
    assert 'enter_mode(mode="dispatch", encounter_id="")' in exploration_prompt
    dispatch, receipt = await game_tools(session, agent=exploration)("enter_mode", mode="dispatch", encounter_id="")
    assert receipt["status"] == "entered_dispatch"
    assert success in dispatch.instructions
    live_session.update_agent(dispatch)
    assert await background._rebuild_warm_layer()
    instructions = dispatch.instructions
    assert bench.ids[0] in instructions
    lines = {
        activity: next(line for line in instructions.splitlines() if activity in line)
        for activity in (success, keep_only, failure)
    }
    assert "Keep the item (keep)" in lines[success] and "Set it aside to sell (sell)" in lines[success]
    assert "Keep the item (keep)" in lines[keep_only] and "(sell)" not in lines[keep_only]
    for choice in ("retry", "abandon"):
        assert f"{OPTIONS[choice]} ({choice})" in lines[failure]
    assert all(activity not in instructions for activity in excluded)
    assert "Read the offered labels aloud" in instructions
    assert 'resolve_activity(kind="crafting", id=<activity id>, decision=<chosen option id>)' in instructions
    registered = next(t for t in dispatch.tools if isinstance(t, FunctionTool) and t.id == "resolve_activity")
    assert registered.info.description is not None
    assert "Read the offered labels aloud" in registered.info.description
    assert "option id" in registered.info.description

    assert (await voice(bench, failure, "retry"))["decision"] == "retry"
    assert await background._rebuild_warm_layer()
    assert failure not in dispatch.instructions and success in dispatch.instructions

    guest = bench.ids[1]
    lifecycle = _live_party(session, *bench.ids)
    try:
        generation = await lifecycle.authorize(guest)
        assert generation is not None
        assert await background._rebuild_warm_layer()
        assert (
            f"FINISHED CRAFTS — Player {guest}\n- Wooden Club (id: {guest_craft}) — Keep the item (keep)"
            in dispatch.instructions
        )
        with session._bind_authenticated_actor(guest, generation, lifecycle.require_authorized):
            collect = game_tools(session, agent=dispatch)
            receipt = await collect("resolve_activity", kind="crafting", id=guest_craft, decision="keep")
        assert receipt["id"] == guest_craft and receipt["decision"] == "keep"
        assert await background._rebuild_warm_layer()
        assert guest_craft not in dispatch.instructions and success in dispatch.instructions
    finally:
        await lifecycle.aclose()


async def test_async_zero_value_craft_offers_only_keep(bench: SimpleNamespace) -> None:
    await setup(bench, "none", "artificer", trained=True)
    async with catalog_override(CLUB, value_base=0):
        activity = await resolve_club(bench, options=[KEEP])
    saved = await db_activity_queries.get_activity(activity)
    assert saved is not None
    assert saved["decision_options"] == saved["outcome"]["decision_options"] == [KEEP]
