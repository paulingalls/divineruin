"""Upgrade the actual contact receipts written by registered movement and strikes."""

import json
from copy import deepcopy
from dataclasses import asdict
from uuid import uuid4

import pytest
from _mortaen_threshold_fixtures import drain
from _patron_engine_fixtures import configure
from _thyra_wrath_fixtures import fighter, saved
from _unbound_path_fixtures import world as world
from _zhael_fate_fixtures import attack
from acceptance.test_encounter_participant_marks_migration import run_migration
from creature_combat_helpers import family_row, translate_creature
from test_patron_engine_thyra_thornwall import CLAW, GIFT, SEGMENT, battlefield, declare, move
from voice_condition_fixtures import participant, spatial_record

import architect_scene
import choir_scene
import combat_round_checkpoint
import db_mutations
import db_queries
import still_scene
from combat_init_participants import enemy_participant
from combat_state import load_snapshot

pytestmark = [pytest.mark.pack_acceptance, pytest.mark.usefixtures("reset_db_pool")]

OLD_KEYS = {
    "structure_contact_round": "thornwall_damage_round",
    "structure_contact_id": "thornwall_id",
    "structure_blocked": "thornwall_blocked",
    "structure_contact_damage": "thornwall_damage",
    "structure_move": "thornwall_move",
}


def historical(value, keys: set[str], found: set[str]):
    if isinstance(value, list):
        return [historical(item, keys, found) for item in value]
    if isinstance(value, dict):
        found.update(value.keys() & keys)
        return {OLD_KEYS[key] if key in keys else key: historical(item, keys, found) for key, item in value.items()}
    return value


async def store_old(world, saved_image: dict, keys: set[str]) -> set[str]:
    found: set[str] = set()
    old = historical(saved_image, keys, found)
    assert isinstance(old, dict)
    await db_mutations.save_combat_state(saved_image["combat_id"], old, conn=world.pool)
    return found


async def upgrade(world, image: dict):
    await run_migration(world.pool, "100_structure_contact.sql")
    restored = await saved(world)
    assert restored.to_dict() == image
    return restored


async def migrate_marker(world, state, enemy_id: str) -> None:
    image = state.to_dict()
    marker = "structure_contact_round"
    assert participant(state, enemy_id).structure_contact_round == state.round_number - 1
    old_key = OLD_KEYS[marker]
    assert await store_old(world, image, {marker}) == {marker}
    with pytest.raises(ValueError, match=rf"{old_key}.*100"):
        await saved(world)
    checkpoint_only = deepcopy(image)
    history = checkpoint_only["round_checkpoints"][-1]["combat"]
    history["participants"] = historical(history["participants"], {marker}, set())
    await db_mutations.save_combat_state(state.combat_id, checkpoint_only, conn=world.pool)
    with pytest.raises(ValueError, match=rf"{old_key}.*100"):
        await saved(world)
    assert await store_old(world, image, {marker}) == {marker}

    scene = combat_round_checkpoint.combat_image(state)
    retained = {"location_id": state.location_id, "status": "dormant", "snapshot": scene}
    old_scene = {**retained, "snapshot": historical(scene, {marker}, set())}
    for module in (architect_scene, still_scene):
        await db_mutations.set_player_flag(world.ids[0], module.key(state.location_id), json.dumps(old_scene))
    source = choir_scene.key(state.location_id)
    derived = translate_creature(family_row("choir"), encounter_id="choir-receipt", enemy_id="source", role="boss")
    owner = asdict(enemy_participant(derived, initiative=20))
    choir = {
        "source_id": source,
        "location_id": state.location_id,
        "status": "dormant",
        "owner": owner,
        "phase": "search",
        "round": state.round_number,
        "party_aggressors": {},
    }
    await db_mutations.set_player_flag(
        world.ids[0], source, json.dumps({**choir, "owner": historical(owner, {marker}, set())})
    )
    await db_mutations.set_player_flag(world.ids[0], "unrelated_flag", json.dumps({"thornwall_damage_round": 8}))

    current = {**image, "combat_id": f"already-current-{uuid4().hex}", "round_checkpoints": []}
    await db_mutations.save_combat_state(current["combat_id"], current, conn=world.pool)
    try:
        world.ctx.userdata.combat_state = await upgrade(world, image)
        raw = await world.pool.fetchval("SELECT data FROM combat_instances WHERE combat_id = $1", current["combat_id"])
        assert json.loads(raw) == current
    finally:
        await db_mutations.delete_combat_state(current["combat_id"], conn=world.pool)
    player = await db_queries.get_player(world.ids[0], conn=world.pool)
    assert player is not None
    assert choir_scene.read(player, state.location_id) == choir
    assert json.loads(player["flags"]["unrelated_flag"]) == {"thornwall_damage_round": 8}
    for module in (architect_scene, still_scene):
        restored = module.read(player, state.location_id)
        assert restored == retained
        assert (
            participant(load_snapshot(restored["snapshot"]), enemy_id).structure_contact_round == state.round_number - 1
        )


async def test_migrated_marker_preserves_contact_budget(world, rolls):
    target = world.ids[0]
    enemy = fighter(
        "marauder", action_pool=[CLAW], multiattack_sequence={"name": "Double Claw", "attacks": ["Claw", "Claw"]}
    )
    other = fighter("walker")
    async with battlefield(world, enemy, other) as call:
        await call("activate", id=GIFT, destination=SEGMENT)
        action = {
            "kind": "multiattack",
            "actor_id": enemy.id,
            "action": "Double Claw",
            "strikes": [{"action": "Claw", "target_id": target, "held_item_id": ""}] * 2,
        }
        with rolls({6: [5, 5, 5, 5]}):
            for round_number in (1, 2):
                await declare(world, call, action, move(other.id, 0))
                first = await call("resolve_phase")
                world.ctx.userdata.combat_state = await saved(world)
                rest, _ = await drain(world, call)
                packets = first["packets"] + rest
                contacts = [p for p in packets if p["actor_id"] == enemy.id and p.get("structure_contact_id")]
                assert len(contacts) == 2 and all(not p["attack_resolved"] for p in contacts)
                assert sum("structure_contact_damage" in p for p in contacts) == 1
                current = await saved(world)
                assert participant(current, enemy.id).hp_current == 50 - 5 * round_number
                (walk,) = [p for p in packets if p["actor_id"] == other.id and p.get("structure_contact_id")]
                assert walk["structure_contact_damage"]["damage"] == 5
                assert participant(current, other.id).hp_current == 50 - 5 * round_number
                if round_number == 1:
                    assert any(
                        p["id"] == enemy.id and p["structure_contact_round"] == 1
                        for checkpoint in current.round_checkpoints
                        for p in checkpoint["combat"]["participants"]
                    )
                    await migrate_marker(world, current, enemy.id)


@pytest.mark.parametrize("melee", [False, True])
async def test_migrated_contact_resumes_without_reroll_or_reposition(world, melee, rolls):
    knight = fighter(
        "knight",
        hp=5,
        action_pool=[CLAW],
        unholy_fortitude={"save": "CON", "dc": 10, "increment": 5, "narration_cue": "It rises."},
    )
    async with battlefield(world, knight) as call:
        await configure(world, "zhael", "warrior", index=1)
        await call("activate", id=GIFT, destination=SEGMENT)
        player, guest = world.ids
        action = {**attack(knight.id, player), "action": "Claw"} if melee else move(knight.id, 0)
        await declare(world, call, action)
        await call("resolve_phase")
        session = world.ctx.userdata
        with rolls({6: [5], 20: [18]}):
            pending = await call("resolve_phase")
            offer = pending["fate_offer"]
            assert offer["roller_id"] == knight.id and offer["roll_kind"] == "save"
            paused = await saved(world)
            original = spatial_record(paused)["positions"][knight.id]
            assert 10 < original["x"] < 20 and participant(paused, knight.id).hp_current == 5
            image = paused.to_dict()
            progress = {"structure_contact_id", "structure_contact_damage"}
            progress.add("structure_blocked" if melee else "structure_move")
            for key in sorted(progress):
                assert await store_old(world, image, {key}) == {key}
                with pytest.raises(ValueError, match=rf"{OLD_KEYS[key]}.*100"):
                    await saved(world)
            assert await store_old(world, image, set(OLD_KEYS)) == progress | {"structure_contact_round"}
            session.combat_state = await upgrade(world, image)
            lifecycle = session.multiplayer_owner.lifecycle
            generation = await lifecycle.authorize(guest)
            assert generation
            with session._bind_authenticated_actor(guest, generation, lifecycle.require_authorized):
                resumed = await call("activate", id="zhael_fates_thread", offer_id=offer["offer_id"], keep="original")
        contact = next(p for p in resumed["packets"] if p.get("structure_contact_id"))
        assert contact["moved_ft"] > 0 and contact["destination"] == original
        assert contact["structure_contact_damage"]["unholy_fortitude"]["success"]
        assert participant(await saved(world), knight.id).hp_current == 1
