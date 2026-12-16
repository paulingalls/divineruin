import json
from unittest.mock import patch

import pytest
from _death_ward_fixtures import concentrating
from _mortaen_threshold_fixtures import (
    FOE,
    active,
    attack_event,
    claw,
    declare,
    events,
    fight,
    follower,
    position,
    rolls,
)
from _spell_heal_fixtures import spell_heal_walk as spell_heal_walk
from _unbound_path_fixtures import row
from _unbound_path_fixtures import world as world
from test_patron_engine_death_ward import SPENT, WARD, enemy_damage, hit, resolve_until, saved_target
from test_patron_engine_valdris import reload_state
from test_temp_hp import assert_pools, patch_player

import conditions
import db_mutations
import db_queries
import event_types as E

# Certifies Death Ward across held damage, Hollowed rise and atomic rollback.
pytestmark = pytest.mark.pack_acceptance


@pytest.mark.parametrize(("damage", "temporary", "context"), [(8, 6, ""), (4, 6, "natural_20"), (16, 6, "")])
async def test_held_hit_previews_without_spending(world, damage, temporary, context):
    await patch_player(world, temp_hp=temporary)
    async with fight(world, hp=3, max_hp=30, archetype="rogue", gifts=SPENT) as call:
        position(world)
        if damage == 16:
            follower(world).damage_affinities = {"resistant": ["slashing"]}
        await declare(world, call, claw(world, damage_type="slashing"))
        face = 20 if context else 15
        with rolls(face, face, damage=damage):
            await resolve_until(call, lambda r: (r["next"].get("waiting_on") or {}).get("stage") == "post_roll")
        event = attack_event(world, active(world).get_participant(FOE).name)
        assert event["damage"] == (8 if damage == 16 else damage * (2 if face == 20 else 1))
        assert event["context"] == context
        await assert_pools(world, 3, temporary)
        await reload_state(world)
        receipt = await resolve_until(call, enemy_damage)
        await assert_pools(world, 1, 0)
        assert receipt["temp_hp_absorbed"] == 6 and not receipt["target_fallen"]


@pytest.mark.parametrize(("intervention", "hp", "pool", "absorbed"), [("dodge", 3, 2, 4), ("inner_fire", 1, 0, 4)])
async def test_reaction_and_live_pool_are_applied_before_landing(world, intervention, hp, pool, absorbed):
    await patch_player(world, temp_hp=6)
    async with fight(world, hp=3, max_hp=30, archetype="rogue", race="draethar", gifts={}) as call:
        position(world)
        await declare(world, call, claw(world))
        with rolls(15, 15, damage=8):
            await resolve_until(call, lambda r: (r["next"].get("waiting_on") or {}).get("stage") == "post_roll")
        await assert_pools(world, 3, 6)
        if intervention == "dodge":
            with world.ctx.userdata._bind_authenticated_actor(world.ids[0], 1, lambda *_: None):
                await call("activate", id="rogue_uncanny_dodge")
        else:
            with rolls(damage=2):
                await call("activate", id="draethar_inner_fire")
        await reload_state(world)
        receipt = await resolve_until(call, enemy_damage)
        await assert_pools(world, hp, pool)
        assert receipt["temp_hp_absorbed"] == absorbed
        gifts = (await row(world, 0))["patron_gifts"]
        assert gifts == ({} if intervention == "dodge" else SPENT)


async def test_draining_hit_spends_temp_hp_before_ward(world):
    await patch_player(world, temp_hp=6)
    async with fight(world, hp=3, max_hp=30, gifts={}) as call:
        attacker = active(world).get_participant(FOE)
        attacker.hp_current, attacker.hp_max = 10, 30
        receipt = await hit(world, call, damage=12, self_heal="damage_dealt")
        await assert_pools(world, 1, 0)
        assert (await row(world, 0))["patron_gifts"][WARD] == {"spent": True}
        assert not receipt["target_fallen"] and receipt["gift_triggered"] == "Death Ward"
        assert "Mortaen decides" in receipt["dm_cue"] and "absorbed 6 damage" in receipt["dm_cue"]
        assert (receipt["temp_hp_absorbed"], receipt["self_healed"]) == (6, 9)
        assert active(world).get_participant(FOE).hp_current == (await saved_target(world, attacker)).hp_current == 19


@pytest.mark.parametrize(("damage", "dies"), [(33, False), (39, True)])
async def test_overkill_excludes_absorbed_damage(world, damage, dies):
    await patch_player(world, temp_hp=6)
    async with fight(world, hp=3, max_hp=30, gifts=SPENT) as call:
        await hit(world, call, damage=damage)
        assert follower(world).is_fallen and follower(world).is_dead is dies
        await assert_pools(world, 0, 0)


@pytest.mark.parametrize("inner", [False, True], ids=["attack", "inner-fire"])
async def test_hollowed_rise_persists_spent_pool_without_echo_hp(world, inner):
    await patch_player(world, temp_hp=6)
    hollowed = conditions.apply_condition([], "hollowed")[0] | {"stage": 2}
    async with fight(world, hp=3, max_hp=30, gifts=SPENT, race="draethar", conditions=[hollowed]) as call:
        if inner:
            with rolls(damage=12):
                receipt = await call("activate", id="draethar_inner_fire")
            rose = receipt["rose_hollowed"]
        else:
            receipt = await hit(world, call, damage=12)
            rose = receipt["target_rose_hollowed"]
        assert rose and follower(world).hp_current == 15
        player = await row(world, 0)
        assert (player["hp"]["current"], player["temp_hp"]) == (3, 0)
        assert (await saved_target(world, follower(world))).temp_hp == 0


@pytest.mark.parametrize("inner", [False, True], ids=["attack", "inner-fire"])
async def test_temp_hp_and_ward_roll_back_with_the_damage(world, inner):
    await patch_player(world, temp_hp=6)
    session = world.ctx.userdata
    pid = world.ids[0]
    async with fight(world, hp=5, max_hp=25, favor=0, race="draethar") as call:
        await concentrating(world)
        if not inner:
            position(world)
            await declare(world, call, claw(world))
            await resolve_until(call, lambda _: active(world).held_actions)

        save = db_mutations.save_combat_state

        async def fail(combat_id, state, *, conn):
            await save(combat_id, state, conn=conn)
            player = await db_queries.get_player(pid, conn=conn)
            assert player is not None
            if player["patron_gifts"].get(WARD, {}).get("spent"):
                assert (player["hp"]["current"], player["temp_hp"]) == (1, 0)
                pending = await db_mutations.load_combat_state(combat_id, conn=conn)
                assert pending is not None and pending.to_dict() == state
                raise RuntimeError("injected after ward and pool writes")

        with patch.object(db_mutations, "save_combat_state", side_effect=fail), rolls(19, 19, damage=12):
            with pytest.raises(RuntimeError, match="after ward and pool writes"):
                for _ in range(12):
                    before = active(world).to_dict()
                    player_before, events_before = await row(world, 0), list(events(world))
                    if inner:
                        await call("activate", id="draethar_inner_fire")
                    else:
                        await call("resolve_phase")
        assert active(world).to_dict() == before
        saved = await db_mutations.load_combat_state(active(world).combat_id, conn=world.pool)
        assert saved is not None and saved.to_dict() == before
        assert await row(world, 0) == player_before and events(world) == events_before
        assert session.concentration.spell_id == "divine_bless"

        committed = []

        async def published(data, **kwargs):
            event = json.loads(data)
            if event["type"] == E.PATRON_ABILITIES_UPDATED:
                observed = await row(world, 0)
                snapshot = await db_mutations.load_combat_state(active(world).combat_id, conn=world.pool)
                assert snapshot is not None
                target = snapshot.get_participant(pid)
                assert target is not None
                committed.append((kwargs["destination_identities"], observed["temp_hp"], target.temp_hp))

        session.room.local_participant.publish_data.side_effect = published
        with rolls(19, 19, damage=12):
            result = (
                await call("activate", id="draethar_inner_fire") if inner else await resolve_until(call, enemy_damage)
            )
        assert result["gift_triggered"] == "Death Ward" and result["temp_hp_absorbed"] == 6
        await assert_pools(world, 1, 0)
        assert committed == [([pid], 0, 0)]


async def test_inner_fire_spends_temp_hp(world):
    await patch_player(world, temp_hp=6)
    async with fight(
        world,
        hp=20,
        max_hp=30,
        patron="kaelen",
        gifts={},
        race="draethar",
    ) as call:
        observed = []

        async def published(data, **_):
            event = json.loads(data)
            if event["type"] == E.COMBAT_UI_UPDATE:
                target = next(p for p in event["combatants"] if p["id"] == world.ids[0])
                saved = await saved_target(world, follower(world))
                observed.append((target["hpCurrent"], (await row(world, 0))["temp_hp"], saved.temp_hp))

        world.ctx.userdata.room.local_participant.publish_data.side_effect = published
        with rolls(damage=4):
            receipt = await call("activate", id="draethar_inner_fire")
        await assert_pools(world, 20, 2)
        assert observed == [(20, 2, 2)]
        assert (receipt["fire_damage"], receipt["hp_remaining"], receipt["temp_hp_absorbed"]) == (4, 20, 4)
        assert "absorbed 4 damage" in receipt["dm_cue"]
