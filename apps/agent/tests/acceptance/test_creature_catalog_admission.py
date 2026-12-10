"""Registered combat entry refuses a corrupt creature without starting a fight."""

import pytest
from acceptance.mawling_harness import MawlingHarness
from acceptance.test_catalog_runtime_admission import corrupt_row
from sample_fixtures import published_payloads

import event_types as E

pytestmark = pytest.mark.shipped_pack_pending


@pytest.mark.asyncio
async def test_combat_entry_refuses_invalid_seeded_creature(reset_db_pool: str) -> None:
    h = MawlingHarness()
    creature_id = "hollow_wisp"
    try:
        await h.prepare(companion=None)
        count = await h.pool.fetchval("SELECT count(*) FROM combat_instances")
        async with corrupt_row(reset_db_pool, "creatures", creature_id, "/schema_typo", True):
            refusal = await h.command("enter_mode", {"mode": "combat", "encounter_id": creature_id}, error=True)
            assert creature_id in refusal and "/schema_typo" in refusal
            assert h.sd.combat_state is None and not h.sd.in_combat
            assert await h.pool.fetchval("SELECT count(*) FROM combat_instances") == count
            assert all(
                event["type"] not in (E.COMBAT_UI_UPDATE, E.COMBAT_STARTED) for event in published_payloads(h.sd.room)
            )
    finally:
        await h.close()
