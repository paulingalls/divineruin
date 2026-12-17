"""Capture the targeted HP packet from a registered healing potion consume."""

import asyncio
import json
from unittest.mock import AsyncMock

from _paid_tests import install_paid_call_guard


async def main() -> None:
    install_paid_call_guard()

    from _item_heal_fixtures import POTION, ItemHealWalk
    from catalog_fixtures import install_session_catalogs

    import db
    import event_types as E
    from dice import scripted_rolls

    install_session_catalogs()
    pool = await db.get_pool()
    try:
        async with ItemHealWalk(pool) as walk:
            await walk.patch(hp={"current": 5, "max": 20}, maxhp_override=-3, temp_hp=3, divine_favor=None)
            await walk.put(quantity=1)
            captures: list[tuple[str, int]] = []

            async def capture(
                data: bytes, *, destination_identities: list[str] | None = None, **_options: object
            ) -> None:
                packet = json.loads(data)
                if packet["type"] == E.HP_CHANGED:
                    assert destination_identities == [walk.player]
                    committed = await walk.row()
                    assert packet["current"] == committed["hp"]["current"] == 12
                    assert packet["max"] == 17
                    assert packet["temp_hp"] == committed["temp_hp"] == 3
                    captures.append((data.decode(), committed["hp"]["current"]))

            room = walk.sd.room
            assert room is not None
            publish = room.local_participant.publish_data
            assert isinstance(publish, AsyncMock)
            publish.side_effect = capture
            with scripted_rolls({4: [2, 3]}):
                receipt = await walk.consume()

            ((serialized, committed_current),) = captures
            assert receipt["item_id"] == POTION and receipt["remaining_quantity"] == 0
            (heal,) = receipt["healing_results"]
            assert heal["target_id"] == walk.player
            assert heal["hp_current"] == committed_current and heal["hp_max"] == 17
            result = {
                "packet": serialized,
                "playerId": walk.player,
                "receiptCurrent": heal["hp_current"],
                "committedCurrent": committed_current,
            }
    finally:
        await db.close_all()
    print(json.dumps(result))


if __name__ == "__main__":
    asyncio.run(main())
