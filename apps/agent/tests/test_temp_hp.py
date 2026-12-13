import json
from dataclasses import replace

import pytest
from _mortaen_threshold_fixtures import (
    FOE,
    active,
    fight,
    follower,
    rolls,
)
from _spell_heal_fixtures import WOUNDS
from _spell_heal_fixtures import spell_heal_walk as spell_heal_walk
from _unbound_path_fixtures import row
from _unbound_path_fixtures import world as world
from test_patron_engine_death_ward import hit, saved_target
from test_patron_engine_valdris import reload_state
from test_spell_heal_landing import heal_die

import db_mutations
import db_queries
import event_types as E


async def patch_player(world, index=0, **fields):
    await world.pool.execute(
        "UPDATE players SET data=data || $2::jsonb WHERE player_id=$1", world.ids[index], json.dumps(fields)
    )


async def assert_pools(world, hp, temporary):
    player = await row(world, 0)
    assert (player["hp"]["current"], player["temp_hp"]) == (hp, temporary)
    live = follower(world)
    assert (live.hp_current, live.temp_hp) == (hp, temporary)
    assert await saved_target(world, live) == live


@pytest.mark.parametrize(
    ("damage", "face", "hp", "temporary", "absorbed"),
    [(10, 15, 16, 0, 6), (4, 15, 20, 2, 4), (6, 15, 20, 0, 6), (0, 15, 20, 6, 0), (10, 1, 20, 6, 0)],
)
async def test_enemy_hit_spends_temp_hp_first(world, damage, face, hp, temporary, absorbed):
    await patch_player(world, temp_hp=6)
    async with fight(
        world, hp=20, max_hp=30, location="fixture_quay", patron="kaelen", guest="fixture_wickwarden", gifts={}
    ) as call:
        receipt = await hit(world, call, damage=damage, face=face)
        await assert_pools(world, hp, temporary)
        if face != 1:
            assert (receipt["temp_hp_absorbed"], receipt["temp_hp_remaining"]) == (absorbed, temporary)
            if absorbed:
                assert f"absorbed {absorbed} damage" in receipt["dm_cue"]


async def test_grant_requires_matching_player_participant(world):
    from temp_hp import grant

    await patch_player(world, temp_hp=8)
    async with fight(
        world, hp=20, max_hp=30, location="fixture_quay", patron="kaelen", guest="fixture_wickwarden", gifts={}
    ):
        async with world.db.transaction() as conn:
            player = (await db_queries.get_players_for_update([world.ids[0]], conn=conn))[world.ids[0]]
            foe = replace(active(world).get_participant(FOE), id=world.ids[0])
            other_player = active(world).get_participant(world.ids[1])
            for invalid in (foe, other_player):
                with pytest.raises(ValueError, match="player"):
                    await grant(world.ids[0], player, 11, participant=invalid, conn=conn)
        assert (await row(world, 0))["temp_hp"] == 8


@pytest.mark.parametrize("combat", [False, True])
async def test_healing_preserves_temp_hp(healer, combat):
    await healer.prepare(WOUNDS)
    ally = await healer.add_player()
    await healer.patch_row(ally, temp_hp=6)
    if combat:
        await healer.fight()
        healer.sd.combat_state.get_participant(ally).temp_hp = 6
        await healer.save()
    with heal_die(5):
        packet = await healer.cast(WOUNDS, targets=[ally], combat=combat)
    current = packet["healing_results"][0]["hp_current"]
    player = await healer.read(ally)
    assert current > 3 and (player["hp"]["current"], player["temp_hp"]) == (current, 6)
    if combat:
        target = (await healer.checkpoint()).get_participant(ally)
        assert (target.hp_current, target.temp_hp) == (current, 6)


async def test_legacy_pool_defaults_to_zero_on_entry_and_reload(world):
    async with fight(
        world, hp=20, max_hp=30, location="fixture_quay", patron="kaelen", guest="fixture_wickwarden", gifts={}
    ):
        assert follower(world).temp_hp == 0
        snapshot = active(world).to_dict()
        for participant in snapshot["participants"]:
            del participant["temp_hp"]
        await db_mutations.save_combat_state(snapshot["combat_id"], snapshot, conn=world.pool)
        await reload_state(world)
        assert follower(world).temp_hp == 0


async def test_inner_fire_spends_temp_hp(world):
    await patch_player(world, temp_hp=6)
    async with fight(
        world,
        hp=20,
        max_hp=30,
        location="fixture_quay",
        patron="kaelen",
        guest="fixture_wickwarden",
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
