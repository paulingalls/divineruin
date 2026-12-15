"""Participant marks survive shipped SQL, reconnect, and registered commands."""

import json
from collections.abc import Callable
from copy import deepcopy
from pathlib import Path

import pytest
from acceptance import test_architect_reentry, test_choir_fight
from acceptance.choir_harness import HOME, ability, defend, move
from acceptance.combat_harness_helpers import declare, fresh_session
from acceptance.test_architect_fight import WORKS, reopen
from acceptance.test_architect_fight import enter as enter_architect
from acceptance.test_choir_fight import finish_round
from acceptance.test_encounter_state_records_migration import historical_image
from acceptance.test_encounter_state_records_migration import migrate as migrate_records
from acceptance.test_encounter_state_records_migration import ordinary as ordinary
from acceptance.test_still_actions import reveal_and_wake
from acceptance.test_still_anchors import enter as enter_still
from acceptance.test_still_anchors import mock_combat_agent_factory as mock_combat_agent_factory
from acceptance.test_still_anchors import spell
from acceptance.test_still_anchors import still as still

import architect_scene
import choir_scene
import combat_spatial
import db_mutations
import db_queries
import still_scene

architect = test_architect_reentry.fight
choir = test_choir_fight.fight

pytestmark = pytest.mark.pack_acceptance

LEGACY = {
    "choir_reaction": ("choir", "reaction", None),
    "choir_silence_exposed": ("choir", "silence_exposed", False),
    "choir_suppression": ("choir", "suppression", None),
    "choir_movement_round": ("choir", "movement_round", None),
    "still_dormant": ("still", "dormant", False),
}


@pytest.mark.parametrize("nested", [False, True], ids=["live", "checkpoint"])
@pytest.mark.parametrize("key", LEGACY)
async def test_legacy_participant_key_is_named_even_at_its_default(ordinary, key, nested):
    state = await ordinary.reload()
    data = state.to_dict()
    combat = data["round_checkpoints"][0]["combat"] if nested else data
    participant = combat["participants"][0]
    participant.pop("family_marks", None)
    participant[key] = LEGACY[key][2]
    await db_mutations.save_combat_state(state.combat_id, data)
    with pytest.raises(ValueError, match=rf"{key}.*096"):
        await db_mutations.load_combat_state(state.combat_id)


@pytest.mark.parametrize(
    ("marks", "diagnostic"),
    [
        ({"architect": None}, "Invalid participant mark"),
        ({"choir": {"moved_round": 1}}, "Unknown Choir participant mark.*moved_round"),
        ({"still": {"dorment": True}}, "Unknown Still participant mark.*dorment"),
        ({"unknown_family": {}}, "Unregistered participant mark.*unknown_family"),
    ],
    ids=["null-mark", "unknown-choir-key", "unknown-still-key", "unregistered-family"],
)
async def test_invalid_participant_mark_is_refused_on_reload(ordinary, marks, diagnostic):
    state = await ordinary.reload()
    data = state.to_dict()
    data["participants"][0]["family_marks"] = marks
    await db_mutations.save_combat_state(state.combat_id, data)
    with pytest.raises(ValueError, match=diagnostic):
        await db_mutations.load_combat_state(state.combat_id)


def historical_participant(participant: dict) -> None:
    marks = participant.pop("family_marks")
    for key, (family, local, default) in LEGACY.items():
        participant[key] = marks.get(family, {}).get(local, default)


def historical_combat(saved: dict, convert: Callable[[dict], None] = historical_participant) -> dict:
    old = deepcopy(saved)
    for image in [old, *(row["combat"] for row in old.get("round_checkpoints", []))]:
        for participant in image["participants"]:
            convert(participant)
    return old


async def run_migration(pool, filename: str) -> None:
    path = Path(__file__).resolve().parents[4] / "scripts/migrations" / filename
    await pool.execute(path.read_text())


async def migrate(pool) -> None:
    await run_migration(pool, "096_encounter_participant_marks.sql")


async def restore_live(harness):
    before = (await harness.reload()).to_dict()
    old = historical_combat(before)
    await db_mutations.save_combat_state(before["combat_id"], old)
    with pytest.raises(ValueError, match="096"):
        await db_mutations.load_combat_state(before["combat_id"])
    await migrate(harness.pool)
    timestamp = "SELECT updated_at FROM combat_instances WHERE combat_id=$1"
    updated = await harness.pool.fetchval(timestamp, before["combat_id"])
    await migrate(harness.pool)
    assert await harness.pool.fetchval(timestamp, before["combat_id"]) == updated
    restored = await db_mutations.load_combat_state(before["combat_id"])
    assert restored is not None
    assert restored.to_dict() == before
    await fresh_session(harness, restored)
    return restored


async def migrate_scene(harness, key: str, receipt: dict, *, from_094: bool = False) -> None:
    old = deepcopy(receipt)
    if "snapshot" in old:
        old["snapshot"] = historical_combat(old["snapshot"])
        if from_094:
            old["snapshot"] = historical_image(old["snapshot"])
    else:
        historical_participant(old["owner"])

    async def apply(pool):
        if from_094:
            await migrate_records(pool)
        await migrate(pool)

    await assert_scene_migration(harness, key, receipt, old, apply)


async def assert_scene_migration(harness, key: str, receipt: dict, old: dict, apply) -> None:
    player_id = harness.players[0]
    await db_mutations.set_player_flag(player_id, key, json.dumps(old))
    await db_mutations.set_player_flag(player_id, "unrelated_flag", "keep")
    for guest in harness.players[1:]:
        await db_mutations.set_player_flag(guest, "unrelated_flag", "guest")
    await apply(harness.pool)
    player = await db_queries.get_player(player_id)
    assert player is not None
    assert json.loads(player["flags"][key]) == receipt
    timestamp = "SELECT updated_at FROM players WHERE player_id=$1"
    updated = await harness.pool.fetchval(timestamp, player_id)
    await apply(harness.pool)
    assert await harness.pool.fetchval(timestamp, player_id) == updated
    assert player["flags"]["unrelated_flag"] == "keep"
    for guest in harness.players[1:]:
        row = await db_queries.get_player(guest)
        assert row is not None and row["flags"]["unrelated_flag"] == "guest"
        assert key not in row["flags"]


async def test_choir_reaction_and_suppression_survive_live_and_scene_migration(choir, rolls):
    await choir.enter()
    player = choir.players[0]
    owner_position = combat_spatial.position(choir.state.spatial, choir.owner_id)
    combat_spatial.place(choir.state, player, {**owner_position, "x": owner_position["x"] + 40})
    await choir.persist()
    with rolls({20: 1, 4: 1, 6: 1}):
        _, packets = await finish_round(choir, ability(choir.owner_id, "Stolen Melody", player))
    assert any(p.get("condition_inflicted") == "charmed" for p in packets)

    round_number = choir.state.round_number
    past_speed = {**owner_position, "x": owner_position["x"] + 90}
    await choir.declare([move(player, past_speed), ability(choir.owner_id, "Silence Void", player)])
    with rolls({20: 20, 6: 1}):
        packets = await choir.drain()
    [forced] = [p for p in packets if p.get("forced_movement")]
    assert forced["actor_id"] == player and forced["destination"] != past_speed
    assert any(p.get("silence_zone") for p in packets)

    restored = await restore_live(choir)
    owner = restored.get_participant(choir.owner_id)
    assert owner is not None
    mark = owner.family_marks["choir"]
    assert mark["reaction"]["kind"] == "spell_redirect"
    assert mark["suppression"]["active"]
    mover = restored.get_participant(player)
    assert mover is not None and mover.family_marks == {"choir": {"movement_round": round_number}}
    assert all(p.family_marks == {} for p in restored.participants if p.id in choir.players[1:])
    assert len(restored.round_checkpoints) >= 2
    next_position = {**forced["destination"], "x": forced["destination"]["x"] + 1}
    facts = await choir.declare([move(player, next_position), defend(choir.owner_id)])
    roster = choir.roster(facts)
    assert "family_marks" not in roster
    [reaction] = roster["automatic_reactions"]
    assert reaction["id"] == "Harmonic Shield" and not reaction["available"]
    with rolls({20: 20, 6: 1}):
        packets = await choir.drain()
    assert any(p.get("destination") == next_position and p["actor_id"] == player for p in packets)
    assert choir.state.round_number == mark["suppression"]["expires_round"]

    await choir.command("end_combat", {"outcome": "fled"})
    player_row = await db_queries.get_player(player)
    retained = choir_scene.read(player_row, restored.location_id)
    assert retained is not None and retained["status"] == "dormant"
    assert retained["owner"]["family_marks"]["choir"]["silence_exposed"]
    await migrate_scene(choir, choir_scene.key(restored.location_id), retained)
    await fresh_session(choir)
    scene = await choir.command("enter_location", {"location_id": HOME})
    await choir.command("enter_mode", {"mode": "combat", "encounter_id": scene["choir"]["encounter_id"]})
    reentered = (await choir.reload()).get_participant(choir.owner_id).family_marks["choir"]
    assert not reentered.get("silence_exposed", False)
    assert reentered["reaction"] == mark["reaction"]
    assert reentered["suppression"] == {**mark["suppression"], "active": False}

    await choir.declare([{"kind": "interact", "actor_id": player, "action": "choir_search_arcana"}])
    with rolls({20: 20, 6: 1}):
        await choir.drain()
    await choir.declare([ability(player, "divine_sacred_flame", choir.owner_id)])
    with rolls({20: 1, 6: 2}):
        packets = await choir.drain()
    [cast] = [p["cast"] for p in packets if p.get("cast")]
    [damage] = cast["damage_results"]
    assert damage["target_id"] == player and damage["damage"] > 0


async def test_still_migration_keeps_dormant_checkpoint_and_awakened_receipt(still, rolls):
    state = await reveal_and_wake(still, rolls=rolls)
    record = state.family_records["still"]
    owner = record["owner_id"]
    anchor = record["pending_rejection"]["anchor_id"]
    assert any(
        p["family_marks"].get("still", {}).get("dormant")
        for row in state.round_checkpoints
        for p in row["combat"]["participants"]
        if p["id"] == owner
    )
    restored = await restore_live(still)
    await declare(still, actor_id=owner, **spell("Rejection"))
    with rolls({20: 20, 6: 5}):
        packets = await still.drain()
    [rejection] = [packet for packet in packets if packet.get("action") == "Rejection"]
    assert rejection["origin_anchor_id"] == anchor
    await still.command("end_combat", {"outcome": "fled"})
    player = await db_queries.get_player(still.players[0])
    receipt = still_scene.read(player, restored.location_id)
    assert receipt is not None
    await migrate_scene(still, still_scene.key(restored.location_id), receipt)
    await fresh_session(still)
    _, reentered = await enter_still(still)
    assert reentered.family_records["still"]["pending_rejection"] is None


async def test_architect_scene_chains_both_migrations(architect):
    await architect.command("end_combat", {"outcome": "fled"})
    player = await db_queries.get_player(architect.players[0])
    receipt = architect_scene.read(player, WORKS)
    assert receipt is not None
    await migrate_scene(architect, architect_scene.key(WORKS), receipt, from_094=True)
    await reopen(architect)
    state = await enter_architect(architect)
    assert state.family_records["architect"] == receipt["snapshot"]["family_records"]["architect"]


async def test_ordinary_old_row_and_preexisting_new_row_migrate_together(ordinary):
    state = await ordinary.reload()
    before = state.to_dict()
    old = historical_combat(before)
    old["participants"][0].pop("choir_reaction")
    await db_mutations.save_combat_state(state.combat_id, old)
    other = {**before, "combat_id": "already-new", "round_checkpoints": []}
    await db_mutations.save_combat_state(other["combat_id"], other)
    await migrate(ordinary.pool)
    restored = await db_mutations.load_combat_state(state.combat_id)
    untouched = await db_mutations.load_combat_state(other["combat_id"])
    assert restored is not None and restored.to_dict() == before
    assert untouched is not None and untouched.to_dict() == other


@pytest.mark.parametrize(
    ("legacy_key", "diagnostic"),
    [("choir_silence_exposed", "invalid Choir exposure"), ("still_dormant", "Invalid Still dormancy")],
)
async def test_migration_keeps_null_booleans_invalid(ordinary, legacy_key, diagnostic):
    state = await ordinary.reload()
    data = state.to_dict()
    actor = data["participants"][0]
    actor.pop("family_marks")
    actor[legacy_key] = None
    await db_mutations.save_combat_state(state.combat_id, data)
    with pytest.raises(ValueError, match=rf"{legacy_key}.*096"):
        await db_mutations.load_combat_state(state.combat_id)
    await migrate(ordinary.pool)
    with pytest.raises(ValueError, match=diagnostic):
        await db_mutations.load_combat_state(state.combat_id)
