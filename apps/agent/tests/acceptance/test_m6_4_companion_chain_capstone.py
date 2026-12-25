# proof-family: companions
"""This companion chain has no TS runtime loader or endpoint; its persisted behavior is Python-only."""

from __future__ import annotations

import math
from unittest.mock import MagicMock

import pytest
from acceptance.seeds import seed_player

import companion_profiles
import db
from companion_profiles import get_companion_profile
from companion_relationship import effective_tier_rank, tier_name
from companion_relationship_queries import (
    apply_errand_affinity,
    hydrate_companion_state,
    query_companion_relationship,
)
from companion_scaling import (
    companion_attacks_to_action_pool,
    scale_companion_stats_to_player_level,
)
from hp_scaling import calculate_max_hp

_SCALING_CASES = (("fixture_rook", 0.75), ("fixture_kite", 0.50))
_LEVELS = (1, 5, 10, 15, 20)
_ARCHETYPE = "warrior"  # a representative player chassis for calculate_max_hp
_CON_MOD = 2


@pytest.fixture(autouse=True)
def stub_companion_hydrate_io():
    """Override the global autouse hydrate stub (tests/conftest.py) so the REAL companion-
    relationship queries — including hydrate_companion_state — run against the testcontainer, the
    whole point of this capstone. Rank/affinity are real by default (no narrow-stub opt-in)."""
    yield


# --- Stage 1: load from the real companions table ----------------------------


@pytest.mark.asyncio
async def test_all_companions_load_from_real_db(reset_db_pool: str) -> None:
    await companion_profiles.load_companion_profiles()
    assert companion_profiles.is_loaded()

    pool = await db.get_pool()
    db_ids = {r["id"] for r in await pool.fetch("SELECT id FROM companions")}
    assert db_ids
    for cid in db_ids:
        assert get_companion_profile(cid).id == cid
    assert get_companion_profile("fixture_rook").default_disposition == "friendly"
    assert get_companion_profile("fixture_kite").non_verbal is True


# --- Stage 2: scale the real profile to the player's level -------------------


@pytest.mark.asyncio
async def test_stats_scale_to_player_level_on_real_catalog(reset_db_pool: str) -> None:
    await companion_profiles.load_companion_profiles()
    # calculate_max_hp reads the player chassis from archetypes.get_archetype_chassis, which the
    # autouse seed_catalogs fixture (tests/catalog_fixtures.py) already populates from content.

    for cid, hp_factor in _SCALING_CASES:
        profile = get_companion_profile(cid)
        # hp_factor is the content contract; pin it AND drive the scaler with it.
        assert profile.scaling_rules.hp_factor == hp_factor, cid
        for level in _LEVELS:
            player_max_hp = calculate_max_hp(_ARCHETYPE, level, _CON_MOD)
            scaled = scale_companion_stats_to_player_level(profile, player_max_hp, level)
            assert scaled.hp == math.floor(player_max_hp * hp_factor), f"{cid} L{level}"
            assert scaled.level == level

    # Rook's AC steps by level band (15 at L1-9, 17 at L10+) — selected by level, not max(ac).
    rook = get_companion_profile("fixture_rook")
    assert scale_companion_stats_to_player_level(rook, 100, 1).ac == 15
    assert scale_companion_stats_to_player_level(rook, 100, 5).ac == 15
    assert scale_companion_stats_to_player_level(rook, 100, 10).ac == 17
    assert scale_companion_stats_to_player_level(rook, 100, 20).ac == 17


@pytest.mark.asyncio
async def test_action_pool_is_mechanical_on_real_catalog(reset_db_pool: str) -> None:
    await companion_profiles.load_companion_profiles()
    # Narrative attack notation ("1d8+STR") translates to mechanical dice the resolver can roll.
    for cid, _ in _SCALING_CASES:
        pool = companion_attacks_to_action_pool(get_companion_profile(cid))
        for action in pool:
            assert action["damage"], f"{cid} {action['name']} lost its dice term"
            assert "STR" not in action["damage"] and "INT" not in action["damage"]
    # Kite's ranged Thrown Clasp sets the top-level ranged flag; Rook's melee does not.
    kite = {a["name"]: a for a in companion_attacks_to_action_pool(get_companion_profile("fixture_kite"))}
    assert kite["Thrown Clasp"].get("ranged") is True
    rook = {a["name"]: a for a in companion_attacks_to_action_pool(get_companion_profile("fixture_rook"))}
    assert rook["Longsword"].get("ranged") is None


# --- Stage 3: relationship tier / gate / persistence / reconnect (real DB) ----


@pytest.mark.asyncio
async def test_relationship_tiers_persist_and_gate_narrative(reset_db_pool: str) -> None:
    await companion_profiles.load_companion_profiles()
    pool = await db.get_pool()
    player_id = "capstone_m4_relationship"  # unique per test (rows persist across the module)

    # Session 1: first meeting — New, no affinity, no narrative unlocked yet.
    cs1 = await hydrate_companion_state(player_id, "fixture_rook", "Rook", player_level=1, conn=pool)
    assert cs1.session_count == 1 and cs1.affinity == 0
    rel = await query_companion_relationship(player_id, "fixture_rook", conn=pool)
    assert rel["tier"] == "new" and rel["rank"] == 1 and rel["unlocks"] == []

    # Errands nudge affinity to the threshold (AFFINITY_PER_TIER=3): floor New(1) -> Warming(2).
    for expected in (1, 2, 3):
        assert await apply_errand_affinity(player_id, "fixture_rook", 1, conn=pool) == expected
    rel = await query_companion_relationship(player_id, "fixture_rook", conn=pool)
    assert rel["affinity"] == 3 and rel["rank"] == 2 and rel["tier"] == "warming"

    # Reconnect = a new session: hydrate again -> session_count increments, affinity PERSISTS.
    cs2 = await hydrate_companion_state(player_id, "fixture_rook", "Rook", player_level=1, conn=pool)
    assert cs2.session_count == 2 and cs2.affinity == 3
    row = await pool.fetchrow(
        "SELECT session_count, affinity FROM companion_relationships WHERE player_id=$1 AND companion_id=$2",
        player_id,
        "fixture_rook",
    )
    assert row["session_count"] == 2 and row["affinity"] == 3

    # Drive the session floor to Trusted (>=6); affinity nudge -> Bonded (rank 4).
    while (
        await hydrate_companion_state(player_id, "fixture_rook", "Rook", player_level=1, conn=pool)
    ).session_count < 6:
        pass
    rel = await query_companion_relationship(player_id, "fixture_rook", conn=pool)
    assert rel["session_count"] >= 6 and rel["rank"] == 4 and rel["tier"] == "bonded"
    # Named tiers gate NARRATIVE reveals only — Bonded unlocks Rook's lost ferry + stone secrets.
    blob = " ".join(rel["unlocks"])
    assert "lost ferry" in blob and "spare clapper" in blob
    # Effective rank is re-derived from the authoritative inputs, not the cached column.
    assert tier_name(effective_tier_rank(rel["session_count"], rel["affinity"])) == "bonded"


# --- Stage 4: combat stat block is relationship-independent (real persisted state) ---


@pytest.mark.asyncio
async def test_combat_block_is_relationship_independent(reset_db_pool: str) -> None:
    """Enter real combat with bonded state; pure profile comparisons cannot detect combat reading relationship rank."""
    from combat_init import _start_combat_impl
    from session_data import SessionData

    await companion_profiles.load_companion_profiles()
    pool = await db.get_pool()
    player_id = "capstone_m4_combat"
    await seed_player(
        pool, player_id=player_id, class_="mage", location_id="fixture_quay"
    )  # _DEFAULT_PLAYER: level 2, hp.max 28

    # Advance the PERSISTED relationship to Bonded so the hydrated CompanionState carries a high
    # session_count + affinity into combat.
    while (
        await hydrate_companion_state(player_id, "fixture_rook", "Rook", player_level=1, conn=pool)
    ).session_count < 6:
        pass
    for _ in range(3):
        await apply_errand_affinity(player_id, "fixture_rook", 1, conn=pool)
    bonded = await hydrate_companion_state(player_id, "fixture_rook", "Rook", player_level=1, conn=pool)
    rel = await query_companion_relationship(player_id, "fixture_rook", conn=pool)
    assert rel["rank"] >= 4 and bonded.affinity >= 3, "relationship genuinely bonded in the DB"

    # Run real combat entry with the bonded companion in the session.
    ctx = MagicMock()
    ctx.userdata = SessionData(player_id=player_id, location_id="fixture_quay", companion=bonded)
    ctx.session.current_agent = None
    await _start_combat_impl(ctx, encounter_id="hollow_wisp", encounter_description="A wisp coalesces.")

    companion_part = next(p for p in ctx.userdata.combat_state.participants if p.type == "companion")

    # Expected = the pure profile-scaler block at the player's level/HP (28 max, level 2) — the
    # companion's bonded session_count/affinity must NOT have moved any combat number.
    profile = get_companion_profile("fixture_rook")
    expected = scale_companion_stats_to_player_level(profile, 28, 2)
    assert companion_part.hp_max == expected.hp
    assert companion_part.hp_current == expected.hp
    assert companion_part.ac == expected.ac
    assert companion_part.level == expected.level
    assert companion_part.attributes == expected.attributes
    assert companion_part.action_pool == companion_attacks_to_action_pool(profile)
