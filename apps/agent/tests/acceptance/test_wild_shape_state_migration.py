# proof-family: combat
"""Migrate historic form state through real combat and retained scene loads."""

import json
from copy import deepcopy

import asyncpg
import pytest
from acceptance._wild_shape_harness import ABILITY, enter, prepare
from acceptance.choir_harness import HOME
from acceptance.combat_harness_helpers import declare as declare_actor
from acceptance.combat_harness_helpers import fresh_session
from acceptance.gnasher_harness import GnasherHarness
from acceptance.test_architect_fight import WORKS, reopen
from acceptance.test_architect_fight import enter as enter_architect
from acceptance.test_encounter_participant_marks_migration import (
    assert_scene_migration,
    historical_combat,
    run_migration,
)
from acceptance.test_encounter_participant_marks_migration import choir as choir
from acceptance.test_still_anchors import enter as enter_still
from acceptance.test_wild_shape import mock_combat_agent_factory as mock_combat_agent_factory
from acceptance.test_wild_shape import walk as walk

import ability_registry
import architect_scene
import choir_scene
import db_mutations
import db_queries
import still_scene

pytestmark = pytest.mark.pack_acceptance
KEY = "wild_shape"


async def migrate(pool):
    await run_migration(pool, "097_ability_participant_state.sql")


def historical_participant(actor: dict) -> None:
    states = actor["ability_states"]
    actor[KEY] = states.pop(KEY, None)
    if not states:
        del actor["ability_states"]


async def shift(harness):
    await declare_actor(harness, kind="ability", action=ABILITY, targets=[], argument_type="grey_wolf", reshape=[])
    await harness.drain()
    return await harness.reload()


@pytest.fixture
async def shaped(walk):
    pid = await prepare(walk, "druid")
    await enter(walk)
    state = await shift(walk)
    saved = state.to_dict()
    assert (
        next(p for p in saved["round_checkpoints"][-1]["combat"]["participants"] if p["id"] == pid)["ability_states"][
            KEY
        ]["hp_current"]
        == 11
    )
    return saved


@pytest.mark.parametrize("nested", [False, True], ids=["live", "checkpoint"])
@pytest.mark.parametrize("active", [True, False], ids=["active", "null"])
async def test_legacy_field_is_refused(walk, shaped, nested, active):
    image = shaped["round_checkpoints"][-1]["combat"] if nested else shaped
    actor = next(p for p in image["participants"] if (KEY in p["ability_states"]) == active)
    historical_participant(actor)
    await db_mutations.save_combat_state(shaped["combat_id"], shaped)
    with pytest.raises(ValueError, match=r"wild_shape.*097"):
        await db_mutations.load_combat_state(shaped["combat_id"])


async def test_migration_preserves_form_and_checkpoints(walk, shaped):
    combat_id = shaped["combat_id"]
    old = historical_combat(shaped, historical_participant)
    await db_mutations.save_combat_state(combat_id, old)
    other = {**shaped, "combat_id": "already-new", "round_checkpoints": []}
    await db_mutations.save_combat_state(other["combat_id"], other)
    stamp = "SELECT updated_at FROM combat_instances WHERE combat_id=$1"
    untouched = await walk.pool.fetchval(stamp, other["combat_id"])
    await migrate(walk.pool)
    actual = await walk.pool.fetchval("SELECT data FROM combat_instances WHERE combat_id=$1", combat_id)
    assert json.loads(actual) == shaped
    assert await walk.pool.fetchval(stamp, other["combat_id"]) == untouched
    restored = await db_mutations.load_combat_state(combat_id)
    assert restored is not None and restored.to_dict() == shaped
    updated = await walk.pool.fetchval(stamp, combat_id)
    await migrate(walk.pool)
    assert await walk.pool.fetchval(stamp, combat_id) == updated
    await fresh_session(walk, restored)
    result = await walk.command(
        "declare_phase",
        {
            "declarations": [{"kind": "defend", "actor_id": walk.players[0], "reshape": []}],
        },
    )
    assert next(p for p in result["participants"] if p["id"] == walk.players[0])[KEY]["hp_current"] == 11


@pytest.mark.parametrize("invalid_map", [False, True], ids=["different-form", "non-object-map"])
async def test_migration_refuses_conflicting_legacy_state(walk, shaped, invalid_map):
    actor = next(p for p in shaped["participants"] if p["id"] == walk.players[0])
    actor[KEY] = {**actor["ability_states"][KEY], "hp_current": 1}
    if invalid_map:
        actor["ability_states"] = []
    diagnostic = "invalid ability_states" if invalid_map else "conflicting wild_shape"
    combat_id = shaped["combat_id"]
    await db_mutations.save_combat_state(combat_id, shaped)
    try:
        with pytest.raises(asyncpg.InvalidParameterValueError, match=diagnostic):
            await migrate(walk.pool)
    finally:
        saved = await walk.pool.fetchval("SELECT data FROM combat_instances WHERE combat_id=$1", combat_id)
        assert json.loads(saved) == shaped


@pytest.mark.parametrize(
    ("fault", "diagnostic"),
    [
        ("unloaded", "ability registry is not loaded"),
        ("map", "ability_states must be an object"),
        ("key", "unregistered participant ability state 'unknown'"),
        ("entry", "participant ability state 'wild_shape' must be an object"),
        ("empty_pool", "0 < hp_current"),
        ("overfilled", "hp_current <= hp_max"),
        ("hp_type", "hp_current must be an integer"),
        ("hp_max_type", "hp_max must be an integer"),
        ("original_ac_type", "original_ac must be an integer"),
        ("empty_form_id", "form_id must be a nonempty string"),
        ("empty_name", "name must be a nonempty string"),
        ("name_type", "name must be a nonempty string"),
        ("restore_list", "original_action_pool must be an array of objects"),
        ("restore_entry", "original_deferred_effects must be an array of objects"),
    ],
)
async def test_loader_admits_only_valid_registered_state(walk, shaped, monkeypatch, fault, diagnostic):
    actor = next(p for p in shaped["participants"] if p["id"] == walk.players[0])
    states = actor["ability_states"]
    if fault == "unloaded":
        monkeypatch.setattr(ability_registry, "_installed", None)
    elif fault == "map":
        actor["ability_states"] = None
    elif fault == "key":
        states["unknown"] = states.pop(KEY)
    elif fault == "entry":
        states[KEY] = None
    else:
        field, value = {
            "empty_pool": ("hp_current", 0),
            "overfilled": ("hp_current", 12),
            "hp_type": ("hp_current", True),
            "hp_max_type": ("hp_max", 11.0),
            "original_ac_type": ("original_ac", 12.5),
            "empty_form_id": ("form_id", ""),
            "empty_name": ("name", ""),
            "name_type": ("name", 1),
            "restore_list": ("original_action_pool", {}),
            "restore_entry": ("original_deferred_effects", [1]),
        }[fault]
        states[KEY][field] = value
    await db_mutations.save_combat_state(shaped["combat_id"], shaped)
    with pytest.raises(ValueError, match=diagnostic):
        await db_mutations.load_combat_state(shaped["combat_id"])


@pytest.mark.parametrize("scene", [architect_scene, still_scene], ids=["architect", "still"])
async def test_migration_preserves_retained_snapshot(reset_db_pool, scene):
    harness = GnasherHarness()
    location = WORKS if scene is architect_scene else "ashmark_still"
    enter_scene = enter_architect if scene is architect_scene else enter_still
    try:
        await harness.prepare((20,), companion=None, location=location)
        pid = await prepare(harness, "druid", level=20)
        await enter_scene(harness)
        state = await shift(harness)
        form = state.get_participant(pid).ability_states[KEY]
        await harness.command("end_combat", {"outcome": "fled"})
        receipt = scene.read(await db_queries.get_player(pid), location)
        assert receipt is not None
        snapshot = receipt["snapshot"]
        assert next(p for p in snapshot["participants"] if p["id"] == pid)["ability_states"][KEY] == form
        old = {**receipt, "snapshot": historical_combat(snapshot, historical_participant)}
        await assert_scene_migration(harness, scene.key(location), receipt, old, migrate)
        if scene is architect_scene:
            await reopen(harness)
        else:
            await fresh_session(harness)
        await enter_scene(harness)
        assert (await harness.reload()).location_id == location
    finally:
        await harness.close()


async def test_migration_preserves_retained_choir_owner(choir):
    await choir.enter()
    pid = choir.players[0]
    active = choir_scene.read(await db_queries.get_player(pid), HOME)
    await migrate(choir.pool)
    assert choir_scene.read(await db_queries.get_player(pid), HOME) == active

    await choir.command("end_combat", {"outcome": "fled"})
    receipt = choir_scene.read(await db_queries.get_player(pid), HOME)
    assert receipt is not None and receipt["status"] == "dormant"
    old = deepcopy(receipt)
    historical_participant(old["owner"])
    key = choir_scene.key(HOME)
    await db_mutations.set_player_flag(pid, key, json.dumps(old))
    with pytest.raises(ValueError, match=r"wild_shape.*097"):
        await choir_scene.load(choir.sd)
    await assert_scene_migration(choir, key, receipt, old, migrate)
    await fresh_session(choir)
    scene = await choir.command("enter_location", {"location_id": HOME})
    await choir.command("enter_mode", {"mode": "combat", "encounter_id": scene["choir"]["encounter_id"]})
    owner = (await choir.reload()).get_participant(choir.owner_id)
    assert (owner.id, owner.hp_current, owner.ability_states) == (
        receipt["owner"]["id"],
        receipt["owner"]["hp_current"],
        {},
    )
