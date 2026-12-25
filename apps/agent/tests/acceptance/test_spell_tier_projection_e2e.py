# proof-family: progression
"""Read Python's committed spell projections through authenticated REST training routes."""

import json
from collections import deque
from contextlib import contextmanager
from datetime import UTC, datetime
from importlib import import_module
from pathlib import Path

import asyncpg
import httpx
import pytest
from acceptance._activity_shape_helpers import ACTIVITIES, TEMPLATES
from acceptance._activity_shape_helpers import server as server
from acceptance._server import start_server
from acceptance.seeds import award_xp
from acceptance.test_training_catalog_cycle import authenticated_client
from db_reset import reset_db_globals

import character_spells
import db
import db_mutations
import db_queries
import event_types as E
from archetypes import Chassis, parse_archetype_row
from creation_rules import build_character_data
from leveling import SPELL_TIERS, is_spell_tier_unlocked, min_level_for_tier
from rules_engine import XP_FOR_LEVEL

PROGRAM = "arcane_study"
SPELL = "arcane_hold_person"
DIVINE = "divine_spiritual_weapon"
PRIMAL = "primal_call_lightning"
SOURCE_STAMP = "admitted_spell_sources"
pytestmark = pytest.mark.asyncio


def study(spell_id: str) -> dict:
    return {"type": "training", "parameters": {"program_id": PROGRAM, "spell_id": spell_id}}


async def choices(client: httpx.AsyncClient) -> list[str]:
    response = await client.get(TEMPLATES)
    assert response.status_code == 200, response.text
    training = next(group for group in response.json()["groups"] if group["type"] == "training")
    return next(item for item in training["items"] if item["id"] == PROGRAM)["params"]["studiable_spell_ids"]


async def assert_stamp(
    conn: asyncpg.Connection | asyncpg.Pool,
    player_id: str,
    *,
    level: int,
    xp: int,
    sources: list[str],
    archetype: str | Chassis = "mage",
) -> None:
    player = await db_queries.get_player(player_id, conn=conn)
    assert player is not None
    assert player[SOURCE_STAMP] == sources
    assert player["unlocked_spell_tiers"] == sorted(
        tier for tier in SPELL_TIERS if is_spell_tier_unlocked(archetype, tier, level)
    )
    assert (player["level"], player.get("xp", 0)) == (level, xp)


async def test_training_unlocks_at_production_level_up(
    server: tuple[dict[str, str], deque[str]], reset_db_pool: str
) -> None:
    app, _ = server
    pool = await db.get_pool()
    player_id = "tier_progression"
    floor = min_level_for_tier("mage", "standard")
    assert floor is not None
    starting_level = floor - 1
    player = build_character_data("Tern", "human", "mage", None, "", created_at=datetime(2026, 11, 15, tzinfo=UTC))
    await db_mutations.create_player(player_id, None, {**player, "level": starting_level})
    await assert_stamp(pool, player_id, level=starting_level, xp=0, sources=["arcane"])

    async with authenticated_client(app, player_id) as client:
        assert await choices(client) == []
        refused = await client.post(ACTIVITIES, json=study(SPELL))
        assert refused.status_code == 400, refused.text
        assert refused.json()["error"] == f"standard spells are not available at level {starting_level}"
        assert not await pool.fetchval("SELECT EXISTS(SELECT FROM training_activities WHERE player_id=$1)", player_id)

        xp = XP_FOR_LEVEL[floor]
        result, events = await award_xp(player_id, xp, "Spell training progression")
        offered = await choices(client)
        rows = await pool.fetch(
            "SELECT id FROM spells WHERE data->>'spell_tier'='standard' AND data->>'source'='arcane' ORDER BY id"
        )
        assert SPELL in offered
        assert offered == [row["id"] for row in rows]
        await assert_source_refusal(client, pool, player_id, "mage", DIVINE)
        admitted = await client.post(ACTIVITIES, json=study(SPELL))

    assert (result.result.new_xp, result.result.new_level) == (xp, floor)
    by_type = dict(events)
    assert (by_type[E.XP_AWARDED]["player_id"], by_type[E.XP_AWARDED]["new_xp"]) == (player_id, xp)
    assert (by_type[E.LEVEL_UP]["player_id"], by_type[E.LEVEL_UP]["to_level"]) == (player_id, floor)
    await assert_stamp(pool, player_id, level=floor, xp=xp, sources=["arcane"])
    await assert_committed_study(pool, admitted, player_id, SPELL)


async def assert_source_refusal(
    client: httpx.AsyncClient, pool: asyncpg.Pool, player_id: str, class_id: str, spell_id: str
) -> None:
    refused = await client.post(ACTIVITIES, json=study(spell_id))
    assert refused.status_code == 400, refused.text
    assert refused.json()["error"] == f"{class_id} cannot study {spell_id}"
    assert not await pool.fetchval("SELECT EXISTS(SELECT FROM training_activities WHERE player_id=$1)", player_id)


async def assert_committed_study(pool: asyncpg.Pool, admitted: httpx.Response, player_id: str, spell_id: str) -> None:
    assert admitted.status_code == 200, admitted.text
    row = await pool.fetchrow(
        "SELECT player_id, data FROM training_activities WHERE id=$1", admitted.json()["activity_id"]
    )
    assert row is not None
    assert (row["player_id"], json.loads(row["data"])["spell_id"]) == (player_id, spell_id)


async def test_cross_caster_studies_unknown_spells_across_sources(
    server: tuple[dict[str, str], deque[str]], reset_db_pool: str
) -> None:
    app, _ = server
    pool = await db.get_pool()
    player_id = "tier_cross_caster"
    floor = min_level_for_tier("bard", "standard")
    assert floor is not None
    await db_mutations.create_player(player_id, None, {"class": "bard", "level": floor})
    await assert_stamp(pool, player_id, level=floor, xp=0, archetype="bard", sources=["arcane", "divine", "primal"])
    await character_spells.record_learned(player_id, SPELL, "discovery")
    rows = await pool.fetch(
        "SELECT id, data->>'source' AS source FROM spells WHERE data->>'spell_tier'='standard' AND id<>$1 ORDER BY id",
        SPELL,
    )
    async with authenticated_client(app, player_id) as client:
        offered = await choices(client)
        assert {row["source"] for row in rows if row["id"] in offered} == {"arcane", "divine", "primal"}
        assert offered == [row["id"] for row in rows]
        admitted = await client.post(ACTIVITIES, json=study(PRIMAL))
    await assert_committed_study(pool, admitted, player_id, PRIMAL)


async def test_training_reads_alternate_source_stamp(
    server: tuple[dict[str, str], deque[str]], reset_db_pool: str
) -> None:
    app, _ = server
    pool = await db.get_pool()
    player_id = "tier_alternate_source"
    floor = min_level_for_tier("mage", "standard")
    assert floor is not None
    await db_mutations.create_player(player_id, None, {"class": "mage", "level": floor})
    await pool.execute(
        "UPDATE players SET data = jsonb_set(data, ARRAY[$2::text], $3::jsonb) WHERE player_id=$1",
        player_id,
        SOURCE_STAMP,
        json.dumps(["divine"]),
    )
    rows = await pool.fetch(
        "SELECT id FROM spells WHERE data->>'spell_tier'='standard' AND data->>'source'='divine' ORDER BY id"
    )
    async with authenticated_client(app, player_id) as client:
        assert await choices(client) == [row["id"] for row in rows]
        await assert_source_refusal(client, pool, player_id, "mage", SPELL)
        admitted = await client.post(ACTIVITIES, json=study(DIVINE))
    await assert_committed_study(pool, admitted, player_id, DIVINE)


@pytest.mark.parametrize(
    ("stamp_key", "class_id", "route", "replacement"),
    [
        (key, class_id, route, None)
        for key in ("unlocked_spell_tiers", SOURCE_STAMP)
        for class_id in ("mage", "warrior")
        for route in (TEMPLATES, ACTIVITIES)
    ]
    + [(SOURCE_STAMP, "mage", TEMPLATES, "divine")],
)
async def test_classed_training_requires_its_stamp(
    server: tuple[dict[str, str], deque[str]],
    reset_db_pool: str,
    stamp_key: str,
    class_id: str,
    route: str,
    replacement: str | None,
) -> None:
    app, _ = server
    pool = await db.get_pool()
    player_id = f"bad_spell_stamp_{class_id}"
    await db_mutations.create_player(player_id, None, {"class": class_id, "level": 3})
    if replacement is None:
        await pool.execute("UPDATE players SET data = data - $2::text WHERE player_id=$1", player_id, stamp_key)
    else:
        await pool.execute(
            "UPDATE players SET data = jsonb_set(data, ARRAY[$2::text], $3::jsonb) WHERE player_id=$1",
            player_id,
            stamp_key,
            json.dumps(replacement),
        )
    async with authenticated_client(app, player_id) as client:
        response = await client.get(route) if route == TEMPLATES else await client.post(route, json=study(SPELL))
    assert response.status_code == 500, response.text
    assert response.json()["error"] == f"Player {player_id} has no valid {stamp_key} stamp"


async def test_spell_tier_stamp_follows_class_assignment(
    server: tuple[dict[str, str], deque[str]], reset_db_pool: str
) -> None:
    app, _ = server
    player_id = "tier_class_assignment"
    initial = await db_mutations.create_player(player_id, None, {})
    assert "unlocked_spell_tiers" not in initial
    assert SOURCE_STAMP not in initial
    mage = await db_mutations.create_player(player_id, None, {"class": "mage", "level": 2, "name": "Tern"})
    assert mage["name"] == "Tern"
    assert mage[SOURCE_STAMP] == ["arcane"]
    assert mage["unlocked_spell_tiers"] == sorted(
        tier for tier in SPELL_TIERS if is_spell_tier_unlocked("mage", tier, 2)
    )
    async with authenticated_client(app, player_id) as client:
        level_zero_mage = await db_mutations.create_player(player_id, None, {"class": "mage", "level": 0})
        assert level_zero_mage["unlocked_spell_tiers"] == []
        assert level_zero_mage[SOURCE_STAMP] == ["arcane"]
        assert await choices(client) == []
        response = await client.post(ACTIVITIES, json=study(SPELL))
        assert response.status_code == 400, response.text
        assert response.json()["error"] == "standard spells are not available at level 0"

        warrior = await db_mutations.create_player(player_id, None, {"class": "warrior", "level": 2, "name": "Tern"})
        assert warrior["name"] == "Tern"
        assert warrior["unlocked_spell_tiers"] is None
        stored_warrior = await db_queries.get_player(player_id)
        assert stored_warrior is not None
        assert stored_warrior[SOURCE_STAMP] is None
        assert await choices(client) == []
        response = await client.post(ACTIVITIES, json=study(SPELL))
        assert response.status_code == 400, response.text
        assert response.json()["error"] == f"warrior cannot study {SPELL}"

        classless = await db_mutations.create_player(player_id, None, {})
        assert "unlocked_spell_tiers" not in classless
        assert SOURCE_STAMP not in classless
        assert await choices(client) == []
        response = await client.post(ACTIVITIES, json=study(SPELL))
        assert response.status_code == 400, response.text
        assert response.json()["error"] == f"Player cannot study {SPELL}"


async def test_reseed_refreshes_authored_and_live_spell_tiers(
    fresh_migrated_db: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[4] / "scripts"))
    seed_content = import_module("seed_content")
    snapshot = seed_content.checked_snapshot()
    floor = min_level_for_tier("mage", "standard")
    assert floor is not None
    authored_id = "authored_tier_mage"
    live_id = "live_tier_mage"
    authored_level = floor + 1
    snapshot["players.json"].append(
        {
            **snapshot["players.json"][0],
            "player_id": authored_id,
            "class": "mage",
            "level": authored_level,
            "xp": XP_FOR_LEVEL[authored_level],
        }
    )
    levels = {authored_id: authored_level, live_id: floor}
    monkeypatch.setenv("DATABASE_URL", fresh_migrated_db)
    await reset_db_globals()
    conn = await asyncpg.connect(fresh_migrated_db)
    try:
        async with conn.transaction():
            await seed_content.seed(conn, snapshot=snapshot)
        version = await conn.fetchval("SELECT xmin::text FROM players WHERE player_id=$1", authored_id)
        async with conn.transaction():
            await seed_content.seed(conn, snapshot=snapshot)
        assert await conn.fetchval("SELECT xmin::text FROM players WHERE player_id=$1", authored_id) == version
        await db_mutations.create_player(live_id, None, {"class": "mage", "level": floor, "xp": XP_FOR_LEVEL[floor]})
        with contextmanager(start_server)(fresh_migrated_db) as app:
            for player_id, level in levels.items():
                await assert_stamp(conn, player_id, level=level, xp=XP_FOR_LEVEL[level], sources=["arcane"])
                async with authenticated_client(app, player_id) as client:
                    assert SPELL in await choices(client)
                    started = await client.post(ACTIVITIES, json=study(SPELL))
                    assert started.status_code == 200, started.text
                await conn.execute("DELETE FROM training_activities WHERE id=$1", started.json()["activity_id"])

            await conn.execute(
                "UPDATE players SET data = jsonb_set(data, ARRAY[$2::text], $3::jsonb) WHERE player_id=ANY($1::text[])",
                list(levels),
                SOURCE_STAMP,
                json.dumps(["divine"]),
            )
            mage = next(row for row in snapshot["archetypes.json"] if row["id"] == "mage")
            mage["spell_tier_min_levels"]["standard"] = authored_level + 1
            async with conn.transaction():
                await seed_content.seed(conn, snapshot=snapshot)
            raw = await conn.fetchval("SELECT data FROM archetypes WHERE id='mage'")
            chassis = parse_archetype_row("mage", json.loads(raw))
            for player_id, level in levels.items():
                await assert_stamp(
                    conn, player_id, level=level, xp=XP_FOR_LEVEL[level], archetype=chassis, sources=["arcane"]
                )
                async with authenticated_client(app, player_id) as client:
                    assert await choices(client) == []
                    refused = await client.post(ACTIVITIES, json=study(SPELL))
                    assert refused.status_code == 400, refused.text
                    assert refused.json()["error"] == f"standard spells are not available at level {level}"
    finally:
        await conn.close()
        await db.close_all()
