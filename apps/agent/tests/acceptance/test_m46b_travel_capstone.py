# proof-family: world
"""On these seeded navigation categories, forced march supplies exhaustion; navigation failure alone does not."""

from __future__ import annotations

import json

import pytest
from acceptance._seed_snapshot import local_release as local_release
from acceptance.seeds import seed_player
from sample_fixtures import FixedRng, make_context, make_mock_room, published_payloads

import db
import db_queries
import event_types as E
import travel_tools

_ROAD = "fixture_road"
_DENSE = "fixture_wood"
_CAVE = "fixture_cave"


async def _set_endurance_master(pool, player_id: str) -> None:
    """Give the player the Endurance master tier (Iron Constitution) → Exhausted caps at 3."""
    await pool.execute(
        "INSERT INTO skill_advancement "
        "(player_id, skill_id, tier, use_counter, narrative_moment_ready) "
        "VALUES ($1, 'endurance', 'master', 0, FALSE) "
        "ON CONFLICT (player_id, skill_id) DO UPDATE SET tier = EXCLUDED.tier",
        player_id,
    )


def _exhausted(player: dict) -> dict | None:
    return next((c for c in (player.get("conditions") or []) if c["type"] == "exhausted"), None)


@pytest.mark.usefixtures("local_release")
async def test_m46b_clean_road_segment_arrives_and_clears_travel_state(reset_db_pool: str) -> None:
    assert await db.pin_content_release() is not None
    pool = await db.get_pool()
    player_id = "cap_m46b_road"
    await seed_player(pool, player_id=player_id, class_="skirmisher", location_id=_CAVE)

    ctx = make_context(player_id, location_id=_CAVE, room=make_mock_room())
    result = json.loads(await travel_tools._travel_impl(ctx, _ROAD, "compressed", hours=4, rng=FixedRng(1)))

    assert result["outcome"] == "success"
    assert result["arrived"] is True
    assert result["wrong_area"] is False

    player = await db_queries.get_player(player_id, conn=pool)
    assert player is not None
    assert player["location_id"] == _ROAD  # relocated via the shared arrival path
    assert player.get("travel_state") is None  # cleared on arrival
    assert _exhausted(player) is None  # a clean non-forced trip accrues no exhaustion

    # The HUD follows the arrival (apply_arrival emits LOCATION_CHANGED). established_road has no
    # navigation roll, so NO navigation DICE_ROLL is expected here.
    events = published_payloads(ctx.userdata.room)
    (arrival,) = [event for event in events if event["type"] == E.LOCATION_CHANGED]
    assert arrival["media_prefetch"][:2] == ["harbor_quiet", "dungeon_ancient_hum"]
    assert "fixture_quay" in arrival["media_prefetch"]
    assert not [e for e in events if e.get("type") == E.DICE_ROLL]


async def test_m46b_forced_march_failure_is_lost_and_exhausts(reset_db_pool: str) -> None:
    pool = await db.get_pool()
    player_id = "cap_m46b_lost"
    await seed_player(pool, player_id=player_id, class_="skirmisher", location_id=_CAVE)

    ctx = make_context(player_id, location_id=_CAVE, room=make_mock_room())
    result = json.loads(
        await travel_tools._travel_impl(ctx, _DENSE, "dangerous", hours=12, forced_march=True, rng=FixedRng(1))
    )

    assert result["dc"] == 14
    assert result["outcome"] == "failure"
    assert result["wrong_area"] is True
    assert result["arrived"] is False
    assert result["exhaustion_gained"] == 1  # forced march 12h → (12-8)//4 = 1 stack

    player = await db_queries.get_player(player_id, conn=pool)
    assert player is not None
    assert player["location_id"] == _CAVE  # lost → no relocation
    travel_state = player.get("travel_state")
    assert travel_state is not None
    assert travel_state["destination"] == _DENSE
    assert travel_state["mode"] == "dangerous"
    assert travel_state["wrong_area"] is True

    exhausted = _exhausted(player)
    assert exhausted is not None
    assert exhausted["stacks"] == 1
    assert exhausted["source"] == "travel"

    # dense_forest has a DC, so the navigation roll surfaced on the HUD as a failed check.
    events = published_payloads(ctx.userdata.room)
    assert not [event for event in events if event["type"] == E.LOCATION_CHANGED]
    nav = [e for e in events if e.get("type") == E.DICE_ROLL]
    [packet] = nav
    assert packet["roll_type"] == "navigation_check" and packet["success"] is False
    assert (packet["roll"], packet["modifier"], packet["total"]) == (1, result["total"] - 1, result["total"])
    assert (packet["dramatic"], packet["context"]) == (result["dramatic"], result["context"])


@pytest.mark.usefixtures("local_release")
async def test_m46b_exhaustion_accrues_across_segments_and_respects_iron_cap(reset_db_pool: str) -> None:
    assert await db.pin_content_release() is not None
    pool = await db.get_pool()
    player_id = "cap_m46b_iron"
    await seed_player(pool, player_id=player_id, class_="skirmisher", location_id=_CAVE)
    await _set_endurance_master(pool, player_id)  # Exhausted caps at 3

    ctx = make_context(player_id, location_id=_CAVE, room=make_mock_room())

    # Segment 1: forced march 12h to the road (established_road auto-succeeds) → +1 stack, arrives.
    r1 = json.loads(
        await travel_tools._travel_impl(ctx, _ROAD, "dangerous", hours=12, forced_march=True, rng=FixedRng(20))
    )
    assert r1["arrived"] is True and r1["exhaustion_gained"] == 1
    player = await db_queries.get_player(player_id, conn=pool)
    assert player is not None
    exhausted = _exhausted(player)
    assert exhausted is not None and exhausted["stacks"] == 1
    assert player["location_id"] == _ROAD

    # Segment 2: forced march 16h to dense_forest, passing roll (rng 20) → delta 2, 1→3 (capped).
    r2 = json.loads(
        await travel_tools._travel_impl(ctx, _DENSE, "dangerous", hours=16, forced_march=True, rng=FixedRng(20))
    )
    assert r2["arrived"] is True and r2["exhaustion_gained"] == 2
    arrival = [event for event in published_payloads(ctx.userdata.room) if event["type"] == E.LOCATION_CHANGED][-1]
    assert arrival["new_location"] == _DENSE
    assert arrival["media_prefetch"][:2] == ["harbor_quiet", "dungeon_ancient_hum"]
    assert "fixture_quay" in arrival["media_prefetch"]
    player = await db_queries.get_player(player_id, conn=pool)
    assert player is not None
    exhausted = _exhausted(player)
    assert exhausted is not None and exhausted["stacks"] == 3  # 1 + 2 = 3, at the Iron-Constitution cap
    assert player["location_id"] == _DENSE

    # Segment 3: another 16h forced march (delta 2) → already at cap, stays 3.
    await travel_tools._travel_impl(ctx, _ROAD, "dangerous", hours=16, forced_march=True, rng=FixedRng(1))
    player = await db_queries.get_player(player_id, conn=pool)
    assert player is not None
    exhausted = _exhausted(player)
    assert exhausted is not None and exhausted["stacks"] == 3  # capped — never exceeds 3
