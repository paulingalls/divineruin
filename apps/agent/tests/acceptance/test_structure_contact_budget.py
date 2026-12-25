# proof-family: combat
"""Check contact budgets and held movement through registered combat tools."""

import pytest
from _kismet_fate_fixtures import attack
from _mortaen_threshold_fixtures import drain
from _patron_engine_fixtures import configure
from _thyra_wrath_fixtures import fighter, saved
from _unbound_path_fixtures import world as world
from test_patron_engine_thyra_bramble_wall import CLAW, GIFT, SEGMENT, battlefield, declare, move
from voice_condition_fixtures import participant, spatial_record

pytestmark = [pytest.mark.pack_acceptance, pytest.mark.usefixtures("reset_db_pool")]


async def test_contact_damage_budget_survives_reload(world, rolls):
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
                    world.ctx.userdata.combat_state = current


@pytest.mark.parametrize("melee", [False, True])
async def test_held_contact_resumes_without_reroll_or_reposition(world, melee, rolls):
    knight = fighter(
        "knight",
        hp=5,
        action_pool=[CLAW],
        unholy_fortitude={"save": "CON", "dc": 10, "increment": 5, "narration_cue": "It rises."},
    )
    async with battlefield(world, knight) as call:
        await configure(world, "kismet", "warrior", index=1)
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
            session.combat_state = paused
            lifecycle = session.multiplayer_owner.lifecycle
            generation = await lifecycle.authorize(guest)
            assert generation
            with session._bind_authenticated_actor(guest, generation, lifecycle.require_authorized):
                resumed = await call("activate", id="kismet_fates_thread", offer_id=offer["offer_id"], keep="original")
        contact = next(p for p in resumed["packets"] if p.get("structure_contact_id"))
        assert contact["moved_ft"] > 0 and contact["destination"] == original
        assert contact["structure_contact_damage"]["unholy_fortitude"]["success"]
        assert participant(await saved(world), knight.id).hp_current == 1
