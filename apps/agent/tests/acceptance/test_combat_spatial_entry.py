# proof-family: combat
"""Persisted geometry and public movement on real Postgres."""

import json
from copy import deepcopy
from unittest.mock import patch

import pytest
from acceptance._capstone_helpers import _resolve_round
from acceptance._spatial_helpers import AREA_CASES, move, persisted, pos
from acceptance._spatial_helpers import spatial_entry as spatial_entry
from livekit.agents.llm import ToolError
from pack_files import pack_file
from sample_fixtures import CONTENT_ROOT

import combat_resolve_phase
import combat_turn
import db
import db_content_queries
import db_mutations
import db_queries
from combat_spatial import facts
from declaration_payloads import DefendDecl, MoveDecl
from mode_tools import _enter_mode_impl
from query_tools import _query_info_impl

TEMPLATES = json.loads((pack_file("encounter_templates.json")).read_text())
MIGRATION = CONTENT_ROOT / "scripts/migrations/060_player_speed.sql"


async def test_speed_backfill_preserves_data_and_is_idempotent(spatial_entry):
    pool = await db.get_pool()
    originals = [
        {"name": "old", "sibling": {"nested": 1}},
        {"speed": 35, "other": 2},
        {"speed": 0},
        {"speed": "bad"},
        {"speed": None},
        ["nonobject"],
        "double encoded",
    ]
    ids = []
    for row in originals:
        # Pre-migration rows, some malformed, that no product writer produces: write them raw.
        _, players = await spatial_entry(enter=False)
        await pool.execute("UPDATE players SET data=$2::jsonb WHERE player_id=$1", players[0], json.dumps(row))
        ids.append(players[0])
    await pool.execute(MIGRATION.read_text())
    expected = [{**originals[0], "speed": 30}, *originals[1:]]
    for pid, row in zip(ids, expected, strict=True):
        assert json.loads(await pool.fetchval("SELECT data FROM players WHERE player_id=$1", pid)) == row
    await pool.execute(MIGRATION.read_text())
    for pid, row in zip(ids, expected, strict=True):
        assert json.loads(await pool.fetchval("SELECT data FROM players WHERE player_id=$1", pid)) == row
    row = await db_queries.get_player(ids[0])
    assert row is not None and row["speed"] == 30


@pytest.mark.parametrize("speed", ["missing", None, True, "30", -1, "NaN"])
async def test_entry_refuses_missing_or_malformed_speed_after_migration(spatial_entry, speed):
    ctx, players = await spatial_entry(enter=False, members=2)
    pool = await db.get_pool()
    await pool.execute(MIGRATION.read_text())
    if speed == "missing":
        await pool.execute("UPDATE players SET data=data-'speed' WHERE player_id=$1", players[1])
    else:
        await pool.execute(
            "UPDATE players SET data=jsonb_set(data, '{speed}', $2::jsonb) WHERE player_id=$1",
            players[1],
            json.dumps(speed),
        )
    before = await pool.fetchval("SELECT count(*) FROM combat_instances")
    with patch("combat_resolution.roll_initiative") as roll:
        with pytest.raises(ToolError, match="speed"):
            await _enter_mode_impl(ctx, "combat", "ruins_gnasher_pair", "Invalid speed")
    roll.assert_not_called()
    assert ctx.userdata.combat_state is None
    assert ctx.userdata.room.local_participant.publish_data.call_count == 0
    assert await pool.fetchval("SELECT count(*) FROM combat_instances") == before


@pytest.mark.parametrize("migrated", [False, True])
async def test_created_and_migrated_speed_limits_movement(spatial_entry, migrated):
    ctx, players = await spatial_entry(enter=False)
    pool = await db.get_pool()
    if migrated:
        await pool.execute("UPDATE players SET data=data-'speed' WHERE player_id=$1", players[0])
        await pool.execute(MIGRATION.read_text())
    row = await db_queries.get_player(players[0])
    assert row is not None and row["speed"] == 30
    await _enter_mode_impl(ctx, "combat", "ruins_gnasher_pair", "Move")
    state = ctx.userdata.combat_state
    pid = players[0]
    before = deepcopy(state.to_dict())
    move_fields = {
        "reshape": [],
        "movement_mode": "ground",
        "kind": "move",
        "nythera_step": False,
        "actor_id": pid,
    }
    too_far = MoveDecl.model_validate({**move_fields, "destination": pos(30.0001)})
    with pytest.raises(ToolError, match="exceeds speed"):
        await combat_turn.declare_phase(ctx, [too_far])
    assert ctx.userdata.combat_state.to_dict() == before
    assert (await persisted(state.combat_id)) == before
    payload = MoveDecl.model_validate({**move_fields, "destination": pos(30)})
    with pytest.raises(ToolError, match="more than once"):
        await combat_turn.declare_phase(ctx, [payload, DefendDecl(reshape=[], kind="defend", actor_id=pid)])
    declared = json.loads(await combat_turn.declare_phase(ctx, [payload]))
    assert declared["spatial"] == facts(ctx.userdata.combat_state, pid)
    with pytest.raises(ToolError, match="declaration beat"):
        await combat_turn._declare_phase_impl(ctx, {pid: move(pid, 60)})
    result = await _resolve_round(ctx)
    assert any(packet.get("moved_ft") == 30 for packet in result["packets"])
    saved = await db_mutations.load_combat_state(state.combat_id)
    assert saved is not None and saved.spatial is not None
    assert saved.spatial["positions"][pid] == pos(30)
    assert saved.spatial["speeds"][pid] == 30
    for actor_id in before["spatial"]["positions"]:
        if actor_id != pid:
            assert saved.spatial["positions"][actor_id] == before["spatial"]["positions"][actor_id]


@pytest.mark.parametrize(
    "encounter,actor,area,kind,destination",
    [
        ("bandit_ambush", "bandit_1", "muddy_slope", "mud", pos(30, -15, 10)),
        (
            "fixture_gnasher_stream",
            "gnasher_pack_adult",
            "stream_crossing",
            "water",
            pos(15, -10),
        ),
    ],
)
async def test_authored_ground_doubles_enemy_movement_spend(spatial_entry, encounter, actor, area, kind, destination):
    template = next(row for row in TEMPLATES if row["id"] == encounter)
    areas = template["scene_placement"]["movement_areas"]
    assert set(areas) == {area}
    assert areas[area]["kind"] == kind and areas[area]["excluded_actor_ids"] == []
    ctx, _ = await spatial_entry(encounter=encounter)
    combat_id = ctx.userdata.combat_state.combat_id
    enemy_hp = ctx.userdata.combat_state.get_participant(actor).hp_current
    await combat_turn._declare_phase_impl(ctx, {actor: {**move(actor), "destination": destination}})
    result = await _resolve_round(ctx)
    packet = next(p for p in result["packets"] if p.get("actor_id") == actor and "moved_ft" in p)
    assert packet["resolved"]
    assert (packet["moved_ft"], packet["movement_spent_ft"], packet["destination"]) == (10, 20, destination)
    saved = await persisted(combat_id)
    assert saved["spatial"]["positions"][actor] == destination
    assert saved["spatial"]["movement_areas"] == areas
    assert saved["ability_records"] == {}
    assert "zone_entries" not in packet and "ability_effects" not in result
    assert next(p["hp_current"] for p in saved["participants"] if p["id"] == actor) == enemy_hp


async def test_authored_zone_entry_and_actor_centered_membership(spatial_entry):
    pool = await db.get_pool()
    original = await db_content_queries.get_encounter_template("ruins_gnasher_pair")
    assert original is not None
    authored = deepcopy(original)
    authored["scene_placement"]["locations"]["choir_core"] = pos(30)
    authored["scene_placement"]["zones"] = {
        "silence_sphere": {"center_id": "choir_core", "radius_ft": 5},
        "gnasher_aura": {"center_id": "gnasher_1", "radius_ft": 10},
    }
    try:
        await pool.execute(
            "UPDATE encounter_templates SET data=$2::jsonb WHERE id=$1", authored["id"], json.dumps(authored)
        )
        ctx, response = await spatial_entry()
        pid = ctx.userdata.player_id
        assert set(response["spatial"]["zones"]) == {"silence_sphere", "gnasher_aura"}
        assert response["spatial"]["locations"]["choir_core"] == pos(30)
        await combat_turn._declare_phase_impl(ctx, {pid: move(pid)})
        await _resolve_round(ctx)
        saved = await db_mutations.load_combat_state(ctx.userdata.combat_state.combat_id)
        assert saved is not None and saved.spatial is not None
        assert pid in facts(saved, pid)["zones"]["silence_sphere"]["members"]
    finally:
        await pool.execute(
            "UPDATE encounter_templates SET data=$2::jsonb WHERE id=$1", original["id"], json.dumps(original)
        )


@pytest.mark.parametrize(
    "mutation", ["missing", "coverage", "point", "center", "radius", "collision", *AREA_CASES["invalid"]]
)
async def test_missing_or_invalid_placement_refuses_before_roll(spatial_entry, mutation):
    pool = await db.get_pool()
    original = await db_content_queries.get_encounter_template("ruins_gnasher_pair")
    assert original is not None
    bad = deepcopy(original)
    scene = bad["scene_placement"]
    if mutation == "missing":
        del bad["scene_placement"]
    if mutation == "coverage":
        scene["actors"].pop("gnasher_1")
    if mutation == "point":
        scene["party_start"]["x"] = True
    if mutation == "center":
        scene["zones"]["z"] = {"center_id": "unknown", "radius_ft": 1}
    if mutation == "radius":
        scene["zones"]["z"] = {"center_id": "gnasher_1", "radius_ft": -1}
    if mutation == "collision":
        scene["locations"]["gnasher_1"] = pos()
    if mutation in AREA_CASES["invalid"]:
        scene["movement_areas"] = AREA_CASES["invalid"][mutation]
    ctx, _ = await spatial_entry(enter=False)
    before = await pool.fetchval("SELECT count(*) FROM combat_instances")
    try:
        await pool.execute("UPDATE encounter_templates SET data=$2::jsonb WHERE id=$1", bad["id"], json.dumps(bad))
        with patch("combat_resolution.roll_initiative") as roll:
            with pytest.raises(ToolError):
                await _enter_mode_impl(ctx, "combat", bad["id"], "Invalid placement")
        roll.assert_not_called()
        assert ctx.userdata.combat_state is None
        assert ctx.userdata.room.local_participant.publish_data.call_count == 0
        assert await pool.fetchval("SELECT count(*) FROM combat_instances") == before
    finally:
        await pool.execute(
            "UPDATE encounter_templates SET data=$2::jsonb WHERE id=$1", original["id"], json.dumps(original)
        )


@pytest.mark.parametrize("failure", ["after_move", "after_save"])
async def test_failed_phase_restores_positions_and_zones(spatial_entry, failure):
    ctx, _ = await spatial_entry()
    pid = ctx.userdata.player_id
    await combat_turn._declare_phase_impl(ctx, {pid: move(pid)})
    state = ctx.userdata.combat_state
    state.spatial["zones"]["actor_zone"] = {"center_id": pid, "radius_ft": 10}
    await db_mutations.save_combat_state(state.combat_id, state.to_dict())
    before = deepcopy(state.to_dict())
    player_before = await db_queries.get_player(pid)
    calls = ctx.userdata.room.local_participant.publish_data.call_count
    original_packet = combat_resolve_phase._resolve_one_packet
    original_save = db_mutations.save_combat_state

    async def fail_packet(session, working, *args, **kwargs):
        await original_packet(session, working, *args, **kwargs)
        assert working.spatial["positions"][pid] == pos(30)
        working.spatial["zones"]["actor_zone"]["radius_ft"] = 99
        raise RuntimeError("injected after move")

    async def fail_save(combat_id, data, **kwargs):
        await original_save(combat_id, data, **kwargs)
        assert data["spatial"]["positions"][pid] == pos(30)
        raise RuntimeError("injected after save")

    target = "combat_resolve_phase._resolve_one_packet" if failure == "after_move" else "db_mutations.save_combat_state"
    with patch(target, side_effect=fail_packet if failure == "after_move" else fail_save):
        with pytest.raises(RuntimeError, match="injected"):
            await combat_turn._resolve_phase_impl(ctx)
    assert ctx.userdata.combat_state.to_dict() == before
    assert (await persisted(state.combat_id)) == before
    assert await db_queries.get_player(pid) == player_before
    assert ctx.userdata.room.local_participant.publish_data.call_count == calls


async def test_held_reload_uses_committed_positions(spatial_entry):
    ctx, _ = await spatial_entry()
    pid = ctx.userdata.player_id
    await combat_turn._declare_phase_impl(ctx, {pid: move(pid), "gnasher_1": {"type": "defend"}})
    raw = await combat_turn._resolve_phase_impl(ctx)
    assert isinstance(raw, str)
    first = json.loads(raw)
    assert first["spatial"] == facts(ctx.userdata.combat_state, pid)
    assert first["spatial"]["positions"][pid] == pos(30)
    saved = await db_mutations.load_combat_state(ctx.userdata.combat_state.combat_id)
    assert saved is not None and saved.spatial is not None
    assert saved.held_actions
    saved.held_actions[0]["declaration"]["distance_ft"] = 999
    await db_mutations.save_combat_state(saved.combat_id, saved.to_dict())
    ctx.userdata.combat_state = await db_mutations.load_combat_state(saved.combat_id)
    assert ctx.userdata.combat_state is not None
    raw = await combat_turn._resolve_phase_impl(ctx)
    assert isinstance(raw, str)
    resumed = json.loads(raw)
    assert resumed["spatial"] == facts(ctx.userdata.combat_state, pid)
    assert resumed["spatial"]["distances_ft"]["gnasher_1"] != 999
    assert json.loads(await _query_info_impl(ctx, "combat")) == {**resumed["spatial"], "oath_choice": None}


async def test_held_movement_rechecks_committed_eligibility(spatial_entry):
    ctx, _ = await spatial_entry()
    await combat_turn._declare_phase_impl(ctx, {"gnasher_1": move("gnasher_1", 25)})
    await combat_turn._resolve_phase_impl(ctx)
    saved = await db_mutations.load_combat_state(ctx.userdata.combat_state.combat_id)
    assert saved is not None and saved.spatial is not None
    original = deepcopy(saved.spatial)
    enemy = saved.get_participant("gnasher_1")
    assert enemy is not None
    enemy.conditions = [{"type": "restrained", "source": "test", "duration": 2}]
    await db_mutations.save_combat_state(saved.combat_id, saved.to_dict())
    ctx.userdata.combat_state = await db_mutations.load_combat_state(saved.combat_id)
    assert ctx.userdata.combat_state is not None
    result = await _resolve_round(ctx)
    assert any(p.get("resolved") is False for p in result["packets"])
    assert ctx.userdata.combat_state.spatial == original


@pytest.mark.parametrize("defect", ["bad_coordinate", "missing_destination", "unknown_target", "over_budget"])
async def test_corrupt_pending_and_held_destination_refuses_before_roll(spatial_entry, defect):
    for held in (False, True):
        ctx, _ = await spatial_entry()
        pid = "gnasher_1" if held else ctx.userdata.player_id
        await combat_turn._declare_phase_impl(ctx, {pid: move(pid)})
        if held:
            await combat_turn._resolve_phase_impl(ctx)
        state = ctx.userdata.combat_state
        raw = state.held_actions[0]["declaration"] if held else state.pending_declarations[pid]
        if defect == "bad_coordinate":
            raw["destination"]["x"] = "bad"
        if defect == "missing_destination":
            raw["type"] = "MANEUVER"
            del raw["destination"]
        if defect == "unknown_target":
            raw["target_id"] = "missing"
        if defect == "over_budget":
            raw["destination"]["x"] = 999
        await db_mutations.save_combat_state(state.combat_id, state.to_dict())
        before = await persisted(state.combat_id)
        spatial = deepcopy(state.spatial)
        calls = ctx.userdata.room.local_participant.publish_data.call_count
        with patch("check_resolution.dice_roll") as roll:
            with pytest.raises(ToolError):
                await combat_turn._resolve_phase_impl(ctx)
        roll.assert_not_called()
        assert ctx.userdata.combat_state.spatial == spatial
        if not held:
            # A refused stored declaration reopens the declaration beat; RESOLUTION would refuse forever.
            before = {
                **before,
                "beat": "declaration",
                "pending_declarations": {},
            }
        assert await persisted(state.combat_id) == before
        assert ctx.userdata.room.local_participant.publish_data.call_count == calls


@pytest.mark.parametrize("stage", ["declare", "resolve"])
@pytest.mark.parametrize("defect", ["missing_position", "negative_radius", "nonfinite_position"])
async def test_invalid_spatial_refuses_without_write(spatial_entry, stage, defect):
    ctx, _ = await spatial_entry()
    pid = ctx.userdata.player_id
    if stage == "resolve":
        await combat_turn._declare_phase_impl(ctx, {pid: {"type": "defend"}})
    state = ctx.userdata.combat_state
    before = await persisted(state.combat_id)
    if defect == "missing_position":
        state.spatial["positions"].pop(pid)
    if defect == "negative_radius":
        state.spatial["zones"]["invalid"] = {"center_id": pid, "radius_ft": -1}
    if defect == "nonfinite_position":
        state.spatial["positions"][pid]["x"] = float("inf")
    invalid = deepcopy(state.to_dict())
    events = ctx.userdata.room.local_participant.publish_data.call_count
    with patch("db_mutations.save_combat_state", wraps=db_mutations.save_combat_state) as save:
        with patch("check_resolution.dice_roll") as roll:
            with pytest.raises(ToolError):
                if stage == "declare":
                    await combat_turn._declare_phase_impl(ctx, {pid: {"type": "defend"}})
                else:
                    await combat_turn._resolve_phase_impl(ctx)
        roll.assert_not_called()
        save.assert_not_called()
    assert ctx.userdata.combat_state.to_dict() == invalid
    assert await persisted(state.combat_id) == before
    assert ctx.userdata.room.local_participant.publish_data.call_count == events


@pytest.mark.parametrize("data", [[], None, 17, "{}"])
async def test_entry_refuses_nonobject_or_double_encoded_data_after_migration(spatial_entry, data):
    ctx, players = await spatial_entry(enter=False)
    pool = await db.get_pool()
    await pool.execute(MIGRATION.read_text())
    await pool.execute("UPDATE players SET data=$2::jsonb WHERE player_id=$1", players[0], json.dumps(data))
    with patch("combat_resolution.roll_initiative") as roll:
        with pytest.raises(ToolError):
            await _enter_mode_impl(ctx, "combat", "ruins_gnasher_pair", "Corrupt data")
    roll.assert_not_called()
    assert ctx.userdata.combat_state is None
    assert ctx.userdata.room.local_participant.publish_data.call_count == 0
