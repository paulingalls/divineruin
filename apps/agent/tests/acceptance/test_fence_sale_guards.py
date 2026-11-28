import json

import pytest
from acceptance.merchant_harness import fund_merchant, merchant_session
from acceptance.test_fence_sale import DOCKS, FENCE, POTION, marked_selectors, sale_state

import db


@pytest.mark.parametrize("fault", ["different_stack", "gold_write"])
async def test_accepted_offer_preserves_state_on_wrong_stack_or_failed_credit(
    reset_db_pool: str, caplog: pytest.LogCaptureFixture, fault: str
) -> None:
    async with merchant_session(location=DOCKS, npc=FENCE, item=POTION) as sale:
        selectors = await marked_selectors(sale.command, sale.player_id, POTION, 2)
        await fund_merchant(FENCE, 450)
        before = await sale_state(sale.player_id, FENCE)
        (option,) = json.loads((await sale.sell(selectors["thornwatch"], FENCE, 2)).output)["options"]
        if fault == "different_stack":
            other = json.loads((await sale.sell(selectors["accord_guild"], FENCE, 2, option["offer_id"])).output)
            assert other["status"] == "offer" and other["options"][0]["offer_id"] != option["offer_id"]
        else:
            pool = await db.get_pool()
            await pool.execute(f"""
                ALTER TABLE players ADD CONSTRAINT reject_fence_credit
                CHECK (player_id <> '{sale.player_id}' OR (data->>'gold')::numeric <= 7)
            """)
            try:
                failed = await sale.sell(selectors["thornwatch"], FENCE, 2, option["offer_id"])
                assert failed.is_error, failed.output
                assert any("reject_fence_credit" in str(r.exc_info[1]) for r in caplog.records if r.exc_info)
            finally:
                await pool.execute("ALTER TABLE players DROP CONSTRAINT reject_fence_credit")
        assert await sale_state(sale.player_id, FENCE) == before and not sale.packets
