# proof-family: world
"""Exercise the Stage register, unified exploration tools and NPC-presence refusal."""

from __future__ import annotations

import importlib
import json
from collections.abc import AsyncIterator
from unittest.mock import AsyncMock

import pytest
from acceptance.seeds import seed_player, seed_player_with_pools
from livekit.agents.llm import ToolError
from sample_fixtures import make_context, make_mock_room, published_payloads

import db
import event_types as E
from region_types import REGION_CITY, REGION_DUNGEON, REGION_WILDERNESS

_PLAYER_ID = "player_m7_capstone"
_CITY_ID = "test_m7_city"
_WILD_ID = "test_m7_wilderness"
_DUNGEON_ID = "test_m7_dungeon"
_NPC_ID = "test_m7_clerk"

_CITY = {
    "id": _CITY_ID,
    "name": "Test Market",
    "region_type": REGION_CITY,
    "danger_level": 0,
    "atmosphere": "lamplight and the murmur of trade",
    "description": "A small market square.",
    "key_features": ["a notice board"],
    "hidden_elements": [],
    "exits": {"out": {"destination": _WILD_ID}},
    "tags": ["test"],
}
_WILD = {
    **_CITY,
    "id": _WILD_ID,
    "name": "Test Road",
    "region_type": REGION_WILDERNESS,
    "atmosphere": "wind over open grass",
    "description": "An open road.",
    "exits": {"back": {"destination": _CITY_ID}, "down": {"destination": _DUNGEON_ID}},
}
_DUNGEON = {
    **_CITY,
    "id": _DUNGEON_ID,
    "name": "Test Vault",
    "region_type": REGION_DUNGEON,
    "atmosphere": "dripping water in the dark",
    "description": "A low vault.",
    "exits": {"up": {"destination": _WILD_ID}},
}
_NPC = {
    "id": _NPC_ID,
    "name": "Test Clerk",
    "role": "clerk",
    "default_disposition": "neutral",
    "schedule": {"00:00-24:00": _CITY_ID},
}


async def test_ac1_region_register_sourced_from_stage(m7_world, monkeypatch) -> None:
    from hollowed_hallucinations import HallucinationSelections
    from npc_presence import NPCPresence
    from warm_layer import gather_warm_layer

    sd = make_context(player_id=_PLAYER_ID, location_id=m7_world).userdata
    disp = AsyncMock(return_value={})
    monkeypatch.setattr("db_relationship_queries.get_npc_dispositions", disp)

    async def render(location, npcs):
        sd.location_id = location["id"]
        sd.corruption_level = 2 if location["region_type"] == REGION_DUNGEON else 0
        monkeypatch.setattr(
            "db_content_queries.get_location",
            AsyncMock(
                return_value={
                    **location,
                    "region": "fixture_isle",
                    "exits": {},
                }
            ),
        )
        monkeypatch.setattr("db_queries.get_npc_presence", AsyncMock(return_value=NPCPresence([], npcs, {})))
        result = await gather_warm_layer(sd, _PLAYER_ID, object(), HallucinationSelections())
        assert result is not None
        return result.text

    city = await render(_CITY, [_NPC])
    disp.assert_awaited_once()
    disp.reset_mock()
    empty_city = await render(_CITY, [])
    wild = await render(_WILD, [_NPC])
    dungeon = await render(_DUNGEON, [_NPC])
    flipped = await render({**_CITY, "region_type": REGION_DUNGEON}, [_NPC])
    disp.assert_not_awaited()

    assert "REGISTER — Region: City" in city
    assert "training hall" in city
    assert "address: Test Clerk" in city
    assert "  go:" not in city and "EXITS" not in city
    assert "ACTIVE SCENE" not in city and city.count("REGISTER —") == 1
    assert "address:" not in empty_city
    assert "REGISTER — Region: Wilderness" in wild
    assert "There are no shopkeepers out here." in wild and "No NPC commerce" in wild
    assert "REGISTER — Region: Dungeon" in dungeon
    assert "No commerce. No casual NPC conversation." in dungeon and "Traps and puzzles" in dungeon
    assert "HOLLOW CORRUPTION — Stage 2" in dungeon
    # Same location, flipped region_type: the register reads the Stage, so region and register cannot disagree.
    assert "REGISTER — Region: Dungeon" in flipped
    assert "There are no shopkeepers out here." not in flipped
    assert "training hall" not in flipped
    assert all("address:" not in prompt for prompt in (wild, dungeon, flipped))


# --- AC2: the strict-tool ceiling no longer binds (pure) --------------------------------


async def test_ac2_tool_ceiling_no_longer_binds() -> None:
    from activate_tools import activate
    from exploration_agent import EXPLORATION_TOOLS
    from llm_config import MAX_STRICT_TOOLS

    # One unified list (the former city superset + the M4.6b travel verb + the M23 story-002
    # adjust_faction_reputation verb + the M25 Phase-5 story-003 activate verb) with real
    # headroom — not pinned at the 20-strict-tool ceiling that drove the region split
    # (debt e665104c753a). This asserts the ceiling no longer BINDS, not a fixed budget.
    #
    # The floor holds at 2: M25 Phase-5 story-003 folded deploy_veil_anchor (the noun-shaped
    # item-use tool, M24 story-012) into the polymorphic activate verb — a net-zero swap, not
    # a new addition. agent_verbs_and_stages.md §10 settles this polymorphic core the way
    # transact/learn/enter_mode already absorbed their noun-tools.
    assert len(EXPLORATION_TOOLS) < MAX_STRICT_TOOLS
    assert MAX_STRICT_TOOLS - len(EXPLORATION_TOOLS) >= 2
    assert activate in EXPLORATION_TOOLS
    assert "deploy_veil_anchor" not in {t.__name__ for t in EXPLORATION_TOOLS}

    # The per-region agent modules are gone — collapse, not coexistence.
    for module_name in ("city_agent", "wilderness_agent", "dungeon_agent"):
        with pytest.raises(ModuleNotFoundError):
            importlib.import_module(module_name)


# --- AC3: a region crossing keeps ONE warm agent (pure) ---------------------------------


async def test_ac3_region_crossing_keeps_one_warm_agent() -> None:
    from gameplay_agent import create_gameplay_agent, set_agent_region

    agent = create_gameplay_agent(REGION_CITY, _CITY_ID)
    agent_identity = id(agent)
    assert agent._agent_type == REGION_CITY

    # Crossing into the dungeon updates the live instance in place — no new agent, so the
    # cached static/system layer survives the move (movement_tools no longer hands off).
    set_agent_region(agent, REGION_DUNGEON)
    assert id(agent) == agent_identity
    assert agent._agent_type == REGION_DUNGEON


# --- AC4: select resolves across contexts (pure) ----------------------------------------


async def test_ac4_select_resolves_in_exploration_and_dispatch() -> None:
    from choice_tools import select
    from dispatch_agent import DISPATCH_TOOLS
    from exploration_agent import EXPLORATION_TOOLS

    # The same select verb object is reachable in both contexts, so an L5 fork that lands
    # mid-dispatch resolves without a handoff back to exploration.
    assert select in EXPLORATION_TOOLS
    assert select in DISPATCH_TOOLS


# --- AC5: the Stage-driven presence guard fires and doesn't over-fire (integration) -----


@pytest.fixture
async def m7_world(reset_db_pool: str) -> AsyncIterator[str]:
    """Seed the three Stages, the city-scheduled clerk, and the player; clean up after.

    Unique ids isolate the capstone from other acceptance tests on the shared session DB;
    teardown drops the seeded rows and any disposition row AC5 writes.
    """
    pool = await db.get_pool()
    await seed_player(pool, player_id=_PLAYER_ID, location_id=_CITY_ID)
    for loc in (_CITY, _WILD, _DUNGEON):
        await pool.execute(
            """
            INSERT INTO locations (id, data)
            SELECT $1, data || $2::jsonb FROM locations WHERE id = $3
            ON CONFLICT (id) DO UPDATE SET data = EXCLUDED.data
            """,
            loc["id"],
            json.dumps(loc),
            {_CITY_ID: "fixture_quay", _WILD_ID: "fixture_path", _DUNGEON_ID: "fixture_cave"}[loc["id"]],
        )
    await pool.execute(
        "INSERT INTO npcs (id, data) VALUES ($1, $2::jsonb) ON CONFLICT (id) DO UPDATE SET data = $2::jsonb",
        _NPC_ID,
        json.dumps(_NPC),
    )
    # db_content_queries.get_npc is Redis-cached (5-min TTL) and has no invalidation hook;
    # drop any entry left by a prior run so AC5 reads this fixture's fresh insert, not stale
    # data. Best-effort — get_npc itself falls through to the DB when Redis is unavailable.
    await _drop_npc_cache(_NPC_ID)
    try:
        yield _CITY_ID
    finally:
        await pool.execute("DELETE FROM npc_dispositions WHERE player_id = $1", _PLAYER_ID)
        await pool.execute("DELETE FROM npcs WHERE id = $1", _NPC_ID)
        await pool.execute("DELETE FROM locations WHERE id = ANY($1)", [_CITY_ID, _WILD_ID, _DUNGEON_ID])
        await pool.execute("DELETE FROM players WHERE player_id = $1", _PLAYER_ID)
        await _drop_npc_cache(_NPC_ID)


async def _drop_npc_cache(npc_id: str) -> None:
    """Best-effort delete of the get_npc cache key; tolerant of Redis being unavailable."""
    try:
        redis = await db.get_redis()
        await redis.delete(f"npc:{npc_id}")
    except Exception:
        pass


async def test_ac5_disposition_guard_blocks_absent_allows_present(m7_world: str) -> None:
    from session_tools import _update_npc_disposition_impl

    # Absent: the clerk is scheduled at the city, not the dungeon → guard refuses.
    in_dungeon = make_context(player_id=_PLAYER_ID, location_id=_DUNGEON_ID, room=make_mock_room())
    with pytest.raises(ToolError, match="isn't here"):
        await _update_npc_disposition_impl(in_dungeon, _NPC_ID, 1, "tried from afar", grievance="none")

    # Present: at the city (the fixture's yielded Stage) the clerk IS scheduled, so the
    # shift succeeds — the guard does not over-fire on legitimate co-located use.
    in_city = make_context(player_id=_PLAYER_ID, location_id=m7_world, room=make_mock_room())
    result = json.loads(
        await _update_npc_disposition_impl(in_city, _NPC_ID, 1, "helped at the stall", grievance="none")
    )
    assert result["new"] == "friendly"  # neutral default + 1


# --- AC6: activate registered on exploration reaches the OOC ward raise (real Postgres) --

# activate_veil_ward's out-of-combat LOCATION-scope raise branch (session.combat_state is
# None) previously had no reachable caller: activate_veil_ward was registered only on
# combat_agent (debt 67ae0f87df29). Registering activate on exploration makes the branch
# reachable for the first time — this drives it through the real dispatcher, over real SQL.

_OOC_WARD_PLAYER_ID = "player_m25_s003_ooc_ward_cleric"
_OOC_WARD_LOCATION_ID = "test_m25_s003_ooc_ward_hall"


async def test_ac6_activate_raises_an_ooc_location_ward_via_exploration(reset_db_pool: str) -> None:
    from activate_tools import _activate_impl

    pool = await db.get_pool()
    await seed_player_with_pools(
        pool, player_id=_OOC_WARD_PLAYER_ID, class_="cleric", location_id=_OOC_WARD_LOCATION_ID, focus_current=20
    )
    await pool.execute(
        "UPDATE players SET data = jsonb_set(data, '{level}', $2::jsonb) WHERE player_id = $1",
        _OOC_WARD_PLAYER_ID,
        json.dumps(7),
    )

    room = make_mock_room()
    ctx = make_context(_OOC_WARD_PLAYER_ID, location_id=_OOC_WARD_LOCATION_ID, room=room)
    assert ctx.userdata.combat_state is None  # the formerly-dead branch's precondition

    try:
        raw = await _activate_impl(ctx, "veil_ward")
        result = json.loads(raw)
        assert result["active"] is True
        assert result["scope"] == "location"

        row = await pool.fetchrow(
            "SELECT source, dismissible FROM veil_wards WHERE scope_id = $1", _OOC_WARD_LOCATION_ID
        )
        assert row is not None, "activate('veil_ward') OOC must write a location-scope veil_wards row"
        assert row["source"] == "cleric"
        assert row["dismissible"] is True

        ward_events = [p for p in published_payloads(room) if p["type"] == E.VEIL_WARD_CHANGED]
        assert len(ward_events) == 1
        assert ward_events[0]["active"] is True
        assert ward_events[0]["scope_kind"] == "location"
        assert ward_events[0]["scope_id"] == _OOC_WARD_LOCATION_ID
    finally:
        await pool.execute("DELETE FROM veil_wards WHERE scope_id = $1", _OOC_WARD_LOCATION_ID)
        await pool.execute("DELETE FROM players WHERE player_id = $1", _OOC_WARD_PLAYER_ID)
