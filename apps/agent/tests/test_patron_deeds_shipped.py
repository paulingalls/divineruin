import json

import pytest
from test_patron_deeds import judge, read
from test_patron_deeds import player as player

import event_types as E
from patron_deeds import mark_awarded, record_deed
from patron_favor import get_patron_tier
from progression_tools import FavorGrant

# Mixed-action judgment for authored Kaelen and Veythar actions.
pytestmark = pytest.mark.pack_acceptance


@pytest.mark.parametrize(
    "patron,start,pending,awarded,amount,end",
    [
        ("kaelen", 50, ["won_combat", "fled_combat", "discovered_lore"], ["showed_courage"], -1, 49),
        ("kaelen", 99, ["won_combat"], [], 2, 100),
        ("kaelen", 1, ["fled_combat"], [], -3, 0),
        ("kaelen", 50, [], ["showed_courage"], 0, 50),
        ("veythar", 50, ["won_combat", "fled_combat"], [], 0, 50),
    ],
)
async def test_authored_judgment(player, patron, start, pending, awarded, amount, end):
    pool, pid = player
    await pool.execute(
        "UPDATE players SET data=jsonb_set(jsonb_set(data, '{divine_favor,patron}', $2::jsonb),"
        " '{divine_favor,level}', $3::jsonb) WHERE player_id=$1",
        pid,
        json.dumps(patron),
        json.dumps(start),
    )
    async with pool.acquire() as conn, conn.transaction():
        for kind in pending:
            await record_deed(pid, kind, conn=conn)
        for kind in awarded:
            await mark_awarded(pid, kind, conn=conn)
    before = await read(pool, pid)
    assert before["patron_deeds"] == {**dict.fromkeys(pending, "pending"), **dict.fromkeys(awarded, "awarded")}
    grant, events = await judge(pool, pid)
    if amount == 0:
        assert (grant, events) == (None, [])
        assert await read(pool, pid) == dict(before, patron_deeds={})
        return
    assert isinstance(grant, FavorGrant)
    assert (grant.previous_level, grant.new_level, grant.patron_id) == (start, end, patron)
    assert events == [
        (
            E.DIVINE_FAVOR_CHANGED,
            {
                "player_id": pid,
                "patron_id": patron,
                "previous_level": start,
                "new_level": end,
                "amount": end - start,
                "requested_amount": amount,
                "max": 100,
                "last_whisper_level": 3,
                "reason": "Patron deed judgment",
            },
        )
    ]
    after = await read(pool, pid)
    assert after["patron_deeds"] == {}
    assert after["divine_favor"]["level"] == end
    favor = dict(before["divine_favor"], level=end)
    favor["tier"] = get_patron_tier(favor)
    if end > start:
        assert after["divine_favor"]["last_served_at"] > favor["last_served_at"]
        favor["last_served_at"] = after["divine_favor"]["last_served_at"]
    del before["hp"]["effective_max"]
    del after["hp"]["effective_max"]
    assert after == dict(before, divine_favor=favor, patron_deeds={})
