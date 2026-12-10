"""Malformed persisted sale quotes cannot consume a craft or change its owner's gold."""

from types import SimpleNamespace

import pytest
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
    http,
    packets,
    resolve_club,
    state,
    voice,
)
from acceptance._crafted_decision_fixtures import (
    world as world,
)
from acceptance.test_common_bond_crafting import setup
from livekit.agents.llm import ToolError

pytestmark = pytest.mark.shipped_pack_pending

ERROR = "invalid_crafted_sale_quote"


@pytest.mark.parametrize(
    ("surface", "outcome_sql"),
    [
        pytest.param("voice", "data - 'outcome'", id="voice-missing-outcome"),
        pytest.param("http", "data - 'outcome'", id="http-missing-outcome"),
        pytest.param("voice", """data #- '{outcome,price_sp}' #- '{outcome,gold}'""", id="voice-missing-quote"),
        pytest.param("http", """data #- '{outcome,price_sp}' #- '{outcome,gold}'""", id="http-missing-quote"),
        pytest.param("voice", """jsonb_set(data, '{outcome,gold}', '0')""", id="voice-invalid-amount"),
        pytest.param("http", """data #- '{outcome,price_sp}'""", id="required-price"),
        pytest.param("http", """jsonb_set(data, '{outcome,price_sp}', '"81"')""", id="price-type"),
        pytest.param("http", """jsonb_set(data, '{outcome,price_sp}', '1.5')""", id="price-integer"),
        pytest.param("http", """jsonb_set(data, '{outcome,price_sp}', '9007199254740992')""", id="price-maximum"),
        pytest.param("http", """jsonb_set(data, '{outcome,price_sp}', '0')""", id="price-minimum"),
        pytest.param("http", """jsonb_set(data, '{outcome,gold}', '"8.1"')""", id="gold-type"),
        pytest.param("http", """jsonb_set(data, '{outcome,gold}', '0')""", id="gold-exclusive-minimum"),
        pytest.param("http", """jsonb_set(data, '{outcome,gold}', '1.1e304')""", id="gold-maximum"),
    ],
)
async def test_malformed_sale_preserves_state(
    bench: SimpleNamespace, crafting_server: dict, surface: str, outcome_sql: str
) -> None:
    await setup(bench, "aelora", "artificer", trained=True)
    activity = await resolve_club(bench)
    await bench.pool.execute(f"UPDATE async_activities SET data={outcome_sql} WHERE id=$1", activity)
    before = await state(bench, activity)
    sent = packets(bench)

    if surface == "voice":
        error = None
        try:
            await voice(bench, activity, "sell")
        except ToolError as exc:
            error = str(exc)
    else:
        response = await http(crafting_server, bench.ids[0], activity, "sell")
        error = response.json().get("error")
    assert await state(bench, activity) == before
    assert packets(bench) == sent
    assert error is not None and ERROR in error
    if surface == "http":
        assert response.status_code == 409
