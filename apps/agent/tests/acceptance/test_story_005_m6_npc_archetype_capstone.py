"""A served role-archetype response reaches the TS loader's actual consumer; boot alone would not certify its contents."""

from __future__ import annotations

from collections.abc import Iterator

import httpx
import pytest
from acceptance._server import mint_server_jwt, start_server

import db
import npcs
import role_archetypes

_DISPOSITION_LADDER = ("hostile", "unfriendly", "neutral", "friendly", "trusted")


@pytest.fixture(scope="module")
def capstone_server(migrated_db: str) -> Iterator[dict[str, str]]:
    """Bun REST server bound to the migrated testcontainer, for the module."""
    yield from start_server(migrated_db)


# --- message_event surface (Python load path) --------------------------------


@pytest.mark.asyncio
async def test_role_archetype_catalog_loads_from_real_db(reset_db_pool: str) -> None:
    await role_archetypes.load_role_archetypes()
    assert role_archetypes.is_loaded()
    assert role_archetypes.get_role_archetype("fixture_smith").inventory_pool is not None
    assert role_archetypes.get_role_archetype("fixture_watchkeeper").inventory_pool is None

    pool = await db.get_pool()
    ids = [r["id"] for r in await pool.fetch("SELECT id FROM role_archetypes")]
    assert ids
    for archetype_id in ids:
        # raises ValueError if the loaded catalog dropped a seeded row.
        assert role_archetypes.get_role_archetype(archetype_id).id == archetype_id


@pytest.mark.asyncio
async def test_every_npc_binds_a_resolvable_role_archetype_on_real_db(reset_db_pool: str) -> None:
    await npcs.load_npcs()
    await role_archetypes.load_role_archetypes()
    assert npcs.is_loaded()

    pool = await db.get_pool()
    npc_ids = [r["id"] for r in await pool.fetch("SELECT id FROM npcs")]
    assert npc_ids
    for npc_id in npc_ids:
        npc = npcs.get_npc_sync(npc_id)
        assert npc is not None, npc_id
        # The binding must resolve — a dangling role_archetype raises here.
        role_archetypes.get_role_archetype(npc["role_archetype"])


@pytest.mark.asyncio
async def test_npc_catalog_refuses_invalid_knowledge_before_publication(reset_db_pool: str) -> None:
    await npcs.load_npcs()
    pool = await db.get_pool()
    row = await pool.fetchrow("SELECT id, data FROM npcs WHERE data->'knowledge' ? 'free' ORDER BY id LIMIT 1")
    npc_id = row["id"]
    published = npcs.get_npc_sync(npc_id)
    try:
        await pool.execute(
            """UPDATE npcs SET data = jsonb_set(data, '{knowledge,free,0}', '42') WHERE id = $1""",
            npc_id,
        )
        with pytest.raises(ValueError, match=rf"{npc_id}.*/knowledge/free/0"):
            await npcs.load_npcs()
        assert npcs.get_npc_sync(npc_id) is published
    finally:
        await pool.execute("UPDATE npcs SET data = $2::jsonb WHERE id = $1", npc_id, row["data"])


@pytest.mark.asyncio
async def test_create_npc_from_archetype_over_real_catalog(reset_db_pool: str) -> None:
    assert _DISPOSITION_LADDER == role_archetypes.DISPOSITIONS
    await role_archetypes.load_role_archetypes()

    npc = role_archetypes.create_npc_from_archetype("fixture_smith", {"id": "npc_cap_smith", "name": "Cap Smith"})
    # Override identity fields win.
    assert npc["id"] == "npc_cap_smith"
    assert npc["name"] == "Cap Smith"
    # Archetype-sourced fields are present and dict-shaped (asdict, JSON-normalized).
    assert npc["role_archetype"] == "fixture_smith"
    assert npc["default_disposition"] in _DISPOSITION_LADDER
    assert isinstance(npc["services"], list)
    if npc["combat_stats"] is not None:
        assert isinstance(npc["combat_stats"], dict)


# --- http_websocket surface (TS server load path) ----------------------------


@pytest.mark.asyncio
async def test_role_archetypes_endpoint_round_trips_the_real_catalog(
    capstone_server: dict[str, str], reset_db_pool: str
) -> None:
    # Endpoint round-trip (story-006) replaces the old boot-green stand-in: the Bun
    # server, booted against the seeded testcontainer, serves its loaded role-archetype
    # Exercise the endpoint against the same seeded rows the Python reader sees.
    token = mint_server_jwt(player_id="capstone_player")
    response = httpx.get(
        f"{capstone_server['base_url']}/api/content/role-archetypes",
        headers={"Authorization": f"Bearer {token}"},
        timeout=5.0,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["catalog"] == "role-archetypes"
    served_ids = {item["id"] for item in body["items"]}

    # Cross-language parity: the TS-served ids match the rows Python reads from the same DB.
    pool = await db.get_pool()
    db_ids = {r["id"] for r in await pool.fetch("SELECT id FROM role_archetypes")}
    assert served_ids == db_ids

    bindings = {item["id"]: item["inventory_pool"] for item in body["items"]}
    assert bindings["fixture_smith"] is not None
    assert bindings["fixture_watchkeeper"] is None


async def test_role_catalog_rejects_missing_inventory_pool(reset_db_pool: str) -> None:
    pool = await db.get_pool()
    await role_archetypes.load_role_archetypes()
    previous = role_archetypes.get_role_archetype("fixture_smith")
    original = await pool.fetchval("SELECT data FROM role_archetypes WHERE id='fixture_smith'")
    await pool.execute("""
        UPDATE role_archetypes SET data=jsonb_set(data, '{inventory_pool}', '"missing_pool"')
        WHERE id='fixture_smith'
    """)
    try:
        with pytest.raises(ValueError, match=r"fixture_smith.*inventory_pool.*missing_pool"):
            await role_archetypes.load_role_archetypes()
        assert role_archetypes.get_role_archetype("fixture_smith") is previous
    finally:
        await pool.execute("UPDATE role_archetypes SET data=$1::jsonb WHERE id='fixture_smith'", original)
