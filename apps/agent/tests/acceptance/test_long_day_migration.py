# proof-family: merchant-sales
import json
from datetime import datetime, timedelta
from pathlib import Path

import asyncpg
from acceptance.merchant_harness import (
    EBB,
    EBB_ROOM,
    EXCHANGE,
    PIP,
    SUPPLY_LANE,
    merchant_player_gold,
    merchant_row,
    merchant_session,
    rows,
)
from acceptance.test_consignment import consign, receipt_data
from pack_files import pack_file

import aethos_clock as clock
import db

MIGRATION = Path(__file__).resolve().parents[4] / "scripts/migrations/112_long_day.sql"


def authored_clock() -> dict:
    return json.loads(pack_file("world_clock.json").read_text())


async def migrate_legacy_clock(conn: asyncpg.Connection, expected: dict) -> None:
    legacy = {key: value for key, value in expected.items() if key not in ("day_length_hours", "periods")}
    await conn.execute("UPDATE world_clock SET data = $1::jsonb", json.dumps(legacy))
    await conn.execute(MIGRATION.read_text())
    stored = await conn.fetchval("SELECT data FROM world_clock")
    assert isinstance(stored, str)
    assert json.loads(stored) == expected


async def state(npc: str) -> dict:
    row = await merchant_row(npc)
    assert row is not None
    return row[0]


async def test_migration_preserves_stock_and_both_consignment_ledgers(reset_db_pool, monkeypatch, rolls) -> None:
    pool = await db.get_pool()
    async with (
        merchant_session(npc=PIP, location=SUPPLY_LANE, disposition="friendly") as expired_owner,
        merchant_session(npc=PIP, location=SUPPLY_LANE, disposition="friendly", own_merchant=False) as owner,
        merchant_session(npc=EBB, location=EXCHANGE, held=0) as overdue,
    ):
        async with db.transaction() as conn:
            as_of = await conn.fetchval("SELECT now()")
            assert isinstance(as_of, datetime)
            # At the cutover the old dawn has passed and the new dawn is still ahead.
            epoch = as_of - timedelta(days=200, hours=7)
            expected_clock = {**authored_clock(), "epoch": epoch.isoformat()}
            old_clock = clock.parse_world_clock({**expected_clock, "day_length_hours": 24})
            monkeypatch.setattr(clock, "_clock", old_clock)
            instant = as_of - timedelta(days=9)
            monkeypatch.setattr(clock, "now", lambda: instant)
            with rolls({4: 2}):
                expired = [await consign(expired_owner), await consign(expired_owner)]
                instant = as_of - timedelta(days=2)
                receipt_data(await overdue.browse(EBB))
                instant = as_of
                assert receipt_data(await owner.ledger(PIP)) == {"npc_id": PIP, "entries": []}
                pending = [await consign(owner), await consign(owner)]
            quote = receipt_data(await owner.purchase("rope_hemp", PIP, 1))
            assert receipt_data(await owner.purchase("rope_hemp", PIP, 1, quote["offer_id"]))["status"] == "purchased"
            before = {npc: await state(npc) for npc in (PIP, EBB)}
            assert len(before[PIP]["unreported_returns"]) == len(before[PIP]["consigned_items"]) == 2
            old_today = clock.aethos_day(as_of)
            assert before[EBB]["last_restock_day"] == old_today - 2
            await migrate_legacy_clock(conn, expected_clock)

        try:
            await clock.load_world_clock()
        finally:
            await pool.execute("UPDATE world_clock SET data = $1::jsonb", json.dumps(authored_clock()))
        today = clock.aethos_day(as_of)
        delta = today - old_today
        assert delta != 0
        for npc, previous in before.items():
            previous["last_restock_day"] += delta
            for ledger in ("consigned_items", "unreported_returns"):
                for entry in previous.get(ledger, []):
                    entry["sale_day"] += delta
            assert await state(npc) == previous

        receipt_data(await owner.browse(PIP))
        assert await state(PIP) == before[PIP]
        await overdue.restage(EBB_ROOM)
        receipt_data(await overdue.browse(EBB))
        refreshed = await merchant_row(EBB)
        assert refreshed is not None and refreshed[0]["last_restock_day"] == today
        receipt_data(await overdue.browse(EBB))
        assert await merchant_row(EBB) == refreshed

        owner_before = await rows(expired_owner.player_id)
        returned = receipt_data(await expired_owner.ledger(PIP))["returned"]
        assert [entry["consignment_id"] for entry in returned] == [entry["consignment_id"] for entry in expired]
        assert "returned" not in receipt_data(await expired_owner.ledger(PIP))
        assert await rows(expired_owner.player_id) == owner_before

        due = clock.aethos_dawn(today + 2)
        instant = due - timedelta(milliseconds=1)
        waiting = receipt_data(await owner.ledger(PIP))["entries"]
        assert [(entry["status"], entry["sale_day"]) for entry in waiting] == [("pending", today + 2)] * 2
        entry_id = pending[0]["consignment_id"]
        assert (await owner.collect(PIP, entry_id)).is_error
        instant = due
        ready = receipt_data(await owner.ledger(PIP))["entries"]
        assert [(entry["status"], entry["sale_day"]) for entry in ready] == [("ready", today + 2)] * 2
        balance = await merchant_player_gold(owner.player_id)
        collected = receipt_data(await owner.collect(PIP, entry_id))
        assert collected["status"] == "collected"
        assert (
            (await merchant_player_gold(owner.player_id) - balance) * 10
            == collected["amount_sp"]
            == ready[0]["amount_sp"]
        )
        assert (await owner.collect(PIP, entry_id)).is_error


async def test_migration_updates_clock_without_merchants(reset_db_pool) -> None:
    async with db.transaction() as conn:
        assert await conn.fetchval("SELECT count(*) FROM merchant_state") == 0
        await migrate_legacy_clock(conn, authored_clock())
