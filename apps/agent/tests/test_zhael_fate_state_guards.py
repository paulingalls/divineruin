import pytest
from _patron_engine_fixtures import configure
from _unbound_path_fixtures import row
from _unbound_path_fixtures import world as world
from _zhael_fate_fixtures import game_tools

from query_tools import query_info
from zhael_fate import FATE


async def test_patron_query_rejects_malformed_fate_state(world):
    stored = {FATE: {"uses_spent": True}}
    await configure(world, "zhael", "oracle", patron_gifts=stored)
    call = game_tools(world.ctx.userdata, query_info)
    with pytest.raises(ValueError, match=f"Malformed patron ability state: {FATE}"):
        await call("query_info", kind="patron")
    assert (await row(world, 0))["patron_gifts"] == stored
