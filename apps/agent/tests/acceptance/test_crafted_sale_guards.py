"""Malformed persisted sale quotes cannot consume a craft or change its owner's gold."""

from collections import deque
from collections.abc import Iterator
from types import SimpleNamespace

import pytest
from acceptance._crafted_decision_fixtures import (
    bench as bench,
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
from acceptance._server import start_server
from acceptance.test_common_bond_crafting import setup
from livekit.agents.llm import ToolError

from world_schema import ContentSchemaError

pytestmark = pytest.mark.shipped_pack_pending

ERROR = "invalid_crafted_sale_quote"


@pytest.fixture(scope="module")
def crafting_server(migrated_db: str) -> Iterator[tuple[dict[str, str], deque[str]]]:
    log: deque[str] = deque(maxlen=200)
    for server in start_server(migrated_db, log_tail=log):
        yield server, log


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
    bench: SimpleNamespace, crafting_server: tuple[dict[str, str], deque[str]], surface: str, outcome_sql: str
) -> None:
    await setup(bench, "aelora", "artificer", trained=True)
    activity = await resolve_club(bench)
    await bench.pool.execute(f"UPDATE async_activities SET data={outcome_sql} WHERE id=$1", activity)
    before = await state(bench, activity)
    sent = packets(bench)

    server, log = crafting_server
    missing_outcome = outcome_sql == "data - 'outcome'"
    diagnostic = f"{activity}: /outcome"
    if surface == "voice":
        error = ContentSchemaError if missing_outcome else ToolError
        with pytest.raises(error, match=diagnostic if missing_outcome else ERROR):
            await voice(bench, activity, "sell")
    else:
        response = await http(server, bench.ids[0], activity, "sell")
        if missing_outcome:
            assert response.status_code == 500, response.text
            assert diagnostic in "\n".join(log)
        else:
            assert response.status_code == 409, response.text
            assert response.json()["error"] == ERROR
    assert await state(bench, activity) == before
    assert packets(bench) == sent
