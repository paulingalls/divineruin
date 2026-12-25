# proof-family: inventory-crafting
"""Exercise the Postgres slot claim through authenticated HTTP and registered tools."""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import asyncpg
import httpx
import pytest
from _kismet_fate_fixtures import game_tools
from acceptance._server import mint_server_jwt, start_server
from acceptance.seeds import seed_mentor_training_gates, seed_player, seed_warrior_owning_base
from livekit.agents import ToolError
from sample_fixtures import make_context

import abilities
import ability_variants
import db
import db_mutations
import db_queries
from async_worker_claim import claim_resolving, revert_claim_safe
from companion_profiles import load_companion_profiles
from companion_refusal import assigned_companion_id
from db_activity_queries import get_activity
from dispatch_agent import DispatchAgent
from training_rules import load_training_activity_types

CRAFT = {"recipe_id": "wooden_club"}
TRAIN = {"program_id": "combat_basics"}
VARIANT = "fixture_wide_swing"
YARD = "fixture_training_yard"
FIELD = "fixture_quay"
LAB = "artificers_portable_lab"


@pytest.fixture(scope="module")
def slot_server(migrated_db: str) -> Iterator[dict[str, str]]:
    yield from start_server(migrated_db)


async def _post(server: dict[str, str], player_id: str, kind: str, params: dict) -> httpx.Response:
    async with httpx.AsyncClient(base_url=server["base_url"], timeout=10) as client:
        return await client.post(
            "/api/activities",
            headers={"Authorization": f"Bearer {mint_server_jwt(player_id=player_id)}"},
            json={"type": kind, "parameters": params},
        )


def _voice(player_id: str, location_id: str = "accord_training_hall") -> Any:
    session = make_context(player_id, location_id=location_id).userdata
    call = game_tools(session, agent=DispatchAgent())

    async def authenticated(name: str, **arguments: Any) -> dict:
        with session._bind_authenticated_actor(player_id, 1, lambda *_: None):
            return await call(name, **arguments)

    return authenticated


async def _begin(player_id: str, kind: str, params: dict, *, location_id: str = "accord_training_hall") -> dict:
    return await _voice(player_id, location_id)("begin_activity", activity={"kind": kind, **params})


async def _mentor_setup(pool: asyncpg.Pool, player_id: str) -> None:
    await seed_mentor_training_gates(pool, player_id, "fixture_mentor")
    await abilities.load_abilities()
    await ability_variants.load_ability_variants()
    await load_training_activity_types()


async def _craft_setup(pool: asyncpg.Pool, player_id: str, cls: str, *, location_id: str = "accord_guild_hall") -> None:
    await seed_player(pool, player_id=player_id, class_=cls, location_id=location_id)
    await db_mutations.add_player_known_recipe(player_id, CRAFT["recipe_id"], "field_craft", conn=pool)
    await db_mutations.add_inventory_item(player_id, "oak_wood", 5, tainted=False, conn=pool)


async def _errand_setup(
    pool: asyncpg.Pool, player_id: str, *, location_id: str = "accord_guild_hall", destination: str = "millhaven"
) -> dict:
    await seed_player(pool, player_id=player_id, class_="mage", location_id=location_id)
    await pool.execute(
        """UPDATE players SET data = data || '{"flags": {"companion_met": true}}'::jsonb WHERE player_id = $1""",
        player_id,
    )
    await load_companion_profiles()
    player = await db_queries.get_player(player_id, conn=pool)
    assert player is not None
    companion_id = assigned_companion_id(player)
    assert companion_id
    return {"companion_id": companion_id, "errand_type": "scout", "destination": destination}


async def _slots(pool: asyncpg.Pool, player_id: str, *, training: bool = False) -> dict[str, str]:
    table = "training_activities" if training else "async_activities"
    return dict(await pool.fetch(f"SELECT id, data->>'slot' FROM {table} WHERE player_id = $1", player_id))


async def _side_effects(pool: asyncpg.Pool, player_id: str) -> tuple[list, list]:
    inventory = await pool.fetch(
        "SELECT * FROM player_inventory WHERE player_id = $1 ORDER BY item_id, tainted, stolen_from", player_id
    )
    progress = await pool.fetch(
        "SELECT * FROM mentor_variant_learning_progress WHERE player_id = $1 ORDER BY variant_id", player_id
    )
    return inventory, progress


# The voice refusal keeps the SQL reason first and adds the DM guidance the paid M1.5 judge needs (bd4a28f0).
VOICE_TRAINING_REFUSAL = (
    r"^Training slot is full\. .*cannot start another training cycle or switch programs until"
    r".*offer to check their current cycle"
)
VOICE_COMPANION_REFUSAL = r"^Companion slot is full\. .*Wait for them to return"


def _http_refused(response: httpx.Response, reason: str) -> None:
    assert response.status_code == 400, response.text
    assert response.json() == {"error": reason}


async def _refuse_training(
    server: dict[str, str], pool: asyncpg.Pool, player_id: str, *, async_count: int, training_count: int
) -> None:
    before = await _side_effects(pool, player_id)
    _http_refused(await _post(server, player_id, "training", TRAIN), "Training slot is full")
    assert len(await _slots(pool, player_id)) == async_count
    assert len(await _slots(pool, player_id, training=True)) == training_count
    assert await _side_effects(pool, player_id) == before
    with pytest.raises(ToolError, match=VOICE_TRAINING_REFUSAL):
        await _begin(player_id, "training", TRAIN, location_id=YARD)
    assert len(await _slots(pool, player_id)) == async_count
    assert len(await _slots(pool, player_id, training=True)) == training_count
    assert await _side_effects(pool, player_id) == before
    with pytest.raises(ToolError, match=VOICE_TRAINING_REFUSAL):
        await _voice(player_id, YARD)("learn", kind="variant", id=VARIANT, source="")
    assert len(await _slots(pool, player_id)) == async_count
    assert len(await _slots(pool, player_id, training=True)) == training_count
    assert await _side_effects(pool, player_id) == before


@pytest.mark.parametrize("occupier", ["http", "mentor"])
async def test_training_claim_refuses_each_registered_route(
    slot_server: dict[str, str], reset_db_pool: str, occupier: str
) -> None:
    pool = await db.get_pool()
    player_id = f"player_slot_train_{occupier}"
    await seed_warrior_owning_base(pool, player_id, "warrior_cleaving_blow", location_id=YARD)
    await _mentor_setup(pool, player_id)
    if occupier == "http":
        response = await _post(slot_server, player_id, "training", TRAIN)
        assert response.status_code == 200, response.text
        started = response.json()
    else:
        started = await _voice(player_id, YARD)("learn", kind="variant", id=VARIANT, source="")
        assert started["training_started"] == VARIANT
    await _refuse_training(slot_server, pool, player_id, async_count=0, training_count=1)
    assert await _slots(pool, player_id, training=True) == {started["activity_id"]: "training"}


async def _wait_for_blocker(
    pool: asyncpg.Pool, task: asyncio.Task, blockers: list[int], *, exclude: int | None = None
) -> int | None:
    while not task.done():
        waiter = await pool.fetchval(
            """
            SELECT pid FROM pg_stat_activity
            WHERE pg_blocking_pids(pid) && $1::int[] AND pid IS DISTINCT FROM $2::int
            """,
            blockers,
            exclude,
        )
        if waiter is not None:
            return waiter
    return None


@pytest.mark.parametrize(
    ("starter", "first"),
    [
        ("companion_errand", "voice"),
        ("companion_errand", "http"),
        ("crafting", "voice"),
        ("training", "voice"),
        ("mentor", "voice"),
    ],
)
async def test_empty_slot_serializes_voice_and_http(
    slot_server: dict[str, str], reset_db_pool: str, starter: str, first: str
) -> None:
    pool = await db.get_pool()
    player_id = f"player_slot_race_{starter}_{first}"
    training = starter in {"training", "mentor"}
    if training:
        await seed_warrior_owning_base(pool, player_id, "warrior_cleaving_blow", location_id=YARD)
        await _mentor_setup(pool, player_id)
        kind, params, slot = "training", TRAIN, "training"
        reason, voice_refusal = "Training slot is full", VOICE_TRAINING_REFUSAL
    elif starter == "crafting":
        await _craft_setup(pool, player_id, "warrior", location_id=YARD)
        kind, params, slot = starter, CRAFT, "crafting"
        reason, voice_refusal = "Crafting slot is full", r"^Crafting slot is full\. .*Wait for it to finish"
    else:
        kind, params, slot = (
            starter,
            await _errand_setup(pool, player_id, location_id=YARD, destination="fixture_outer_quay"),
            "companion",
        )
        reason, voice_refusal = "Companion slot is full", VOICE_COMPANION_REFUSAL
    assert not await _slots(pool, player_id)
    assert not await _slots(pool, player_id, training=True)

    async def dispatch(surface: str) -> dict:
        if surface == "voice":
            try:
                if starter == "mentor":
                    return await _voice(player_id, YARD)("learn", kind="variant", id=VARIANT, source="")
                return await _begin(player_id, kind, params, location_id=YARD)
            except ToolError as exc:
                return {"error": str(exc)}
        response = await _post(slot_server, player_id, kind, params)
        if response.status_code != 200:
            _http_refused(response, reason)
        return response.json()

    second = "http" if first == "voice" else "voice"
    table = "training_activities" if training else "async_activities"
    tasks: list[asyncio.Task] = []
    try:
        async with asyncio.timeout(10):
            async with db.transaction() as coordinator:
                # SHARE permits the claim's reads and pauses either writer at the actual insert.
                await coordinator.execute(f"LOCK TABLE {table} IN SHARE MODE")
                coordinator_pid = coordinator.get_server_pid()
                winner = asyncio.create_task(dispatch(first))
                tasks.append(winner)
                first_pid = await _wait_for_blocker(pool, winner, [coordinator_pid])
                assert first_pid is not None, await winner
                loser = asyncio.create_task(dispatch(second))
                tasks.append(loser)
                await _wait_for_blocker(pool, loser, [first_pid, coordinator_pid], exclude=first_pid)
            started, refused = await asyncio.gather(winner, loser)
    finally:
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    assert await _slots(pool, player_id, training=training) == {started["activity_id"]: slot}
    if second == "voice":
        assert re.match(voice_refusal, refused["error"]), refused
    else:
        assert refused == {"error": reason}


@pytest.mark.parametrize("borrower", ["http", "voice"])
async def test_artificer_with_lab_borrows_training_slot_and_blocks_follow_on(
    slot_server: dict[str, str], reset_db_pool: str, borrower: str
) -> None:
    pool = await db.get_pool()
    player_id = f"player_slot_borrow_{borrower}"
    await _craft_setup(pool, player_id, "artificer", location_id=YARD)
    await pool.execute(
        """UPDATE players SET data=jsonb_set(data, '{class}', '"Artificer"') WHERE player_id=$1""", player_id
    )
    await _mentor_setup(pool, player_id)
    await db_mutations.add_inventory_item(
        player_id, LAB, 1, tainted=False, stolen_from="fixture_tidemenders_circle", conn=pool
    )
    await pool.execute(
        "UPDATE player_inventory SET data = data - 'quantity' WHERE player_id = $1 AND item_id = $2", player_id, LAB
    )
    first = await _post(slot_server, player_id, "crafting", CRAFT)
    assert first.status_code == 200, first.text
    if borrower == "http":
        second = await _post(slot_server, player_id, "crafting", CRAFT)
        assert second.status_code == 200, second.text
        borrowed = second.json()
    else:
        borrowed = await _begin(player_id, "crafting", CRAFT, location_id=YARD)
    slots = {first.json()["activity_id"]: "crafting", borrowed["activity_id"]: "training"}
    assert await _slots(pool, player_id) == slots
    workspaces = await pool.fetch(
        "SELECT data->'parameters'->'workspace_access' AS access FROM async_activities WHERE player_id = $1",
        player_id,
    )
    assert all({"workshop", "laboratory"} <= set(json.loads(row["access"])) for row in workspaces)
    await _refuse_training(slot_server, pool, player_id, async_count=2, training_count=0)
    before = await _side_effects(pool, player_id)
    _http_refused(await _post(slot_server, player_id, "crafting", CRAFT), "Both crafting and training slots are full")
    assert await _side_effects(pool, player_id) == before
    assert await _slots(pool, player_id) == slots
    with pytest.raises(ToolError, match=r"^Both crafting and training slots are full\. .*Wait for it to finish"):
        await _begin(player_id, "crafting", CRAFT, location_id=YARD)
    assert await _side_effects(pool, player_id) == before
    assert await _slots(pool, player_id) == slots


@pytest.mark.parametrize("ineligible", ["class", "owner", "item", "tainted", "quantity"])
async def test_crafting_claim_reads_lab_eligibility(
    slot_server: dict[str, str], reset_db_pool: str, ineligible: str
) -> None:
    pool = await db.get_pool()
    player_id = f"player_slot_lab_{ineligible}"
    await _craft_setup(pool, player_id, "skirmisher" if ineligible == "class" else "artificer", location_id=FIELD)
    if ineligible == "class":
        await seed_player(pool, player_id="player_slot_lab_other_class", class_="artificer")
    owner = await seed_player(pool, player_id="player_slot_lab_elsewhere") if ineligible == "owner" else player_id
    item = "oak_wood" if ineligible == "item" else LAB
    await db_mutations.add_inventory_item(owner, item, 1, tainted=ineligible == "tainted", conn=pool)
    if ineligible == "quantity":
        await pool.execute(
            "UPDATE player_inventory SET data = '{\"quantity\": 0}' WHERE player_id = $1 AND item_id = $2",
            player_id,
            LAB,
        )
    access = ["field", "laboratory", "workshop"] if ineligible == "class" else ["field"]
    receipt = await _voice(player_id, FIELD)("query_info", kind="workspaces")
    assert receipt["accessible"] == access
    first = await _post(slot_server, player_id, "crafting", CRAFT)
    assert first.status_code == 200, first.text
    snapshot = await pool.fetchval(
        "SELECT data->'parameters'->'workspace_access' FROM async_activities WHERE id = $1",
        first.json()["activity_id"],
    )
    assert json.loads(snapshot) == access
    before = await _side_effects(pool, player_id)
    with pytest.raises(ToolError, match=r"^Crafting slot is full\. .*Wait for it to finish"):
        await _begin(player_id, "crafting", CRAFT, location_id=YARD)
    assert await _side_effects(pool, player_id) == before
    assert await _slots(pool, player_id) == {first.json()["activity_id"]: "crafting"}


async def test_slot_claim_counts_persisted_lifecycle(slot_server: dict[str, str], reset_db_pool: str) -> None:
    pool = await db.get_pool()
    player_id = "player_slot_lifecycle"
    await _craft_setup(pool, player_id, "mage", location_id=YARD)
    errand = await _errand_setup(pool, player_id, location_id=YARD, destination="fixture_outer_quay")
    await load_training_activity_types()
    craft = await _begin(player_id, "crafting", CRAFT, location_id=YARD)
    sent = await _begin(player_id, "companion_errand", errand, location_id=YARD)
    trained = await _begin(player_id, "training", TRAIN, location_id=YARD)
    slots = {craft["activity_id"]: "crafting", sent["activity_id"]: "companion"}
    assert await _slots(pool, player_id) == slots
    assert await _slots(pool, player_id, training=True) == {trained["activity_id"]: "training"}

    other_id = "player_slot_lifecycle_other"
    await _craft_setup(pool, other_id, "mage", location_id=YARD)
    other_craft = await _begin(other_id, "crafting", CRAFT, location_id=YARD)
    other_cycle = await _begin(other_id, "training", TRAIN, location_id=YARD)
    assert await _slots(pool, other_id) == {other_craft["activity_id"]: "crafting"}
    assert await _slots(pool, other_id, training=True) == {other_cycle["activity_id"]: "training"}

    errand_id = sent["activity_id"]
    async with db.transaction() as conn:
        await get_activity(errand_id, conn=conn, for_update=True)
        assert await claim_resolving(errand_id, conn)
    with pytest.raises(ToolError, match=VOICE_COMPANION_REFUSAL):
        await _begin(player_id, "companion_errand", errand, location_id=YARD)
    assert await _slots(pool, player_id) == slots
    await revert_claim_safe(errand_id)
    await db_mutations.update_activity(errand_id, {"resolve_at": "2000-01-01T00:00:00Z"})
    await _voice(player_id, YARD)("resolve_activity", kind="companion_errand", id=errand_id)
    response = await _post(slot_server, player_id, "companion_errand", errand)
    assert response.status_code == 200, response.text
    assert await _slots(pool, player_id) == {**slots, response.json()["activity_id"]: "companion"}


async def test_migration_claims_existing_unstamped_errand(reset_db_pool: str) -> None:
    pool = await db.get_pool()
    player_id = await seed_player(pool, player_id="player_slot_migration")
    migration = Path(__file__).resolve().parents[4] / "scripts/migrations/078_claim_activity_slot.sql"
    async with pool.acquire() as conn:
        tx = conn.transaction()
        await tx.start()
        try:
            await conn.execute("DROP FUNCTION claim_activity_slot(text, text)")
            await conn.execute("DROP FUNCTION owns_portable_lab(text)")
            await conn.execute(
                "INSERT INTO async_activities (id, player_id, data) VALUES ($1,$2,$3)",
                "activity_pre_slot_migration",
                player_id,
                '{"status": "in_progress", "activity_type": "companion_errand"}',
            )
            await conn.execute(migration.read_text())
            with pytest.raises(asyncpg.PostgresError, match=r"^Companion slot is full$") as refusal:
                async with conn.transaction():
                    await conn.fetchval("SELECT claim_activity_slot($1, 'companion_errand')", player_id)
            assert getattr(refusal.value, "sqlstate", None) == "P7501"
        finally:
            await tx.rollback()
