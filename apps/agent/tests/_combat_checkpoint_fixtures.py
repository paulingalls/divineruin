from unittest.mock import AsyncMock, Mock

import pytest
from sample_fixtures import make_db_mod

import combat_init
import combat_round_checkpoint
import db
import db_content_queries
import oath_timed


@pytest.fixture(autouse=True)
def checkpoint_fake_connections(monkeypatch) -> None:
    read_party = combat_round_checkpoint.read_party
    start = combat_init.start_encounter
    books = oath_timed._books
    assemble = combat_init.assemble_participants

    async def assemble_with_library(*args, queries, **kwargs):
        inventory = queries.get_player_inventory
        if isinstance(inventory, Mock) and inventory._mock_wraps is None:
            kwargs["character_spells_mod"] = Mock(get_known=AsyncMock(return_value=[]))
        return await assemble(*args, queries=queries, **kwargs)

    async def books_on_connection(conn, ids: set[str], *, lock: bool = False):
        if isinstance(conn, Mock):
            return {}
        return await books(conn, ids, lock=lock)

    async def read_on_connection(conn, ids: list[str]) -> dict[str, dict]:
        if isinstance(conn, Mock):
            return {pid: {"data": {}, "inventory": []} for pid in ids}
        return await read_party(conn, ids)

    async def start_on_connection(
        session, state, entry, *, mutations, queries, db_mod, content=db_content_queries, **kwargs
    ):
        save = mutations.save_combat_state
        if db_mod is db and isinstance(save, Mock) and save._mock_wraps is None:
            db_mod, _ = make_db_mod()
        if isinstance(content, Mock) and not isinstance(content.get_loot_table, AsyncMock):
            content.get_loot_table = AsyncMock(return_value={"drops": []})
        return await start(
            session, state, entry, mutations=mutations, queries=queries, db_mod=db_mod, content=content, **kwargs
        )

    monkeypatch.setattr(combat_init, "assemble_participants", assemble_with_library)
    monkeypatch.setattr(combat_round_checkpoint, "read_party", read_on_connection)
    monkeypatch.setattr(combat_init, "start_encounter", start_on_connection)
    monkeypatch.setattr(oath_timed, "_books", books_on_connection)
