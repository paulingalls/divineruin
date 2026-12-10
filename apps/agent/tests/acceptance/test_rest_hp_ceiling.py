"""Permanent death penalties survive recovery through the registered rest verb."""

import json

import httpx
import pytest
from acceptance._server import mint_server_jwt, start_server
from acceptance.first_episode_harness import episode
from acceptance.rest_walk import RestWalk
from acceptance.seeds import seed_player

import db
import db_mutations_resurrection
import db_queries
import session_hydration
from attribute_increase_persistence import patch_player
from patron_passives import effective_hp
from player_hp_projection import stamp_effective_max


@pytest.fixture(scope="module")
def character_server(migrated_db):
    yield from start_server(migrated_db)


async def home_hp(server, player_id):
    async with httpx.AsyncClient(base_url=server["base_url"]) as client:
        response = await client.get(
            f"/api/character/{player_id}", headers={"Authorization": f"Bearer {mint_server_jwt(player_id)}"}
        )
    assert response.status_code == 200, response.text
    return response.json()


async def test_home_reads_hp_from_real_creation(livekit_server, reset_db_pool, tmp_path, character_server):
    for deity, bonus in (("none", 0), ("kaelen", 5)):
        async with episode(livekit_server, tmp_path) as run:
            run.model.commands.extend(
                ("set_creation_choice", {"category": category, "value": value})
                for category, value in (("race", "human"), ("class", "warrior"), ("deity", deity), ("name", "Vale"))
            )
            await run.session.run(user_input="Create Vale with these choices.")
            run.model.commands.append(("finalize_character", {}))
            await run.session.run(user_input="Finalize Vale.")
            receipts = list(run.model.receipts.values())
            assert len(receipts) == 5 and all(not row.is_error for row in receipts), receipts
            saved = await db_queries.get_player(run.player_id)
            assert saved is not None and saved["divine_favor"]["patron"] == deity
            maximum = saved["hp"]["max"] + bonus
            home = await home_hp(character_server, run.player_id)
            assert saved["hp"]["effective_max"] == maximum
            assert home["hp_max"] == maximum == effective_hp(saved)["max"]
            assert home["hp_current"] == maximum


async def test_non_hp_player_patch_refreshes_home_ceiling(reset_db_pool, character_server):
    player_id = "player_hp_patch"
    async with db.transaction() as conn:
        await seed_player(conn, player_id=player_id)
        await stamp_effective_max(player_id, conn=conn)
    before = await home_hp(character_server, player_id)
    async with db.transaction() as conn:
        await patch_player(player_id, {"maxhp_override": -7}, conn=conn)
    after = await home_hp(character_server, player_id)
    assert after["hp_max"] == before["hp_max"] - 7


@pytest.mark.parametrize("penalty", [7, 100])
def test_long_rest_preserves_the_effective_hp_ceiling(harness, penalty, character_server):
    async def check():
        walk = await RestWalk().setup(harness)
        other_player = walk.ids[1]
        other_hp = (await walk.row(other_player))["hp"]
        await walk.solo()
        await walk.pool.execute(
            "UPDATE players SET data=jsonb_set(data, '{divine_favor}', $2::jsonb) WHERE player_id=$1",
            walk.player,
            json.dumps({"patron": "kaelen", "level": 0, "max": 100, "last_whisper_level": 0}),
        )
        await session_hydration.apply_session_favor_decay(walk.sd, walk.player)
        assert (await home_hp(character_server, walk.player))["hp_max"] == 35
        maximum = max(1, 35 - penalty)
        await db_mutations_resurrection.apply_maxhp_override_delta(walk.player, -penalty)
        assert (await home_hp(character_server, walk.player))["hp_max"] == maximum
        await db_mutations_resurrection.revive_player(walk.player, walk.sd.location_id, 1)
        short = await walk.command("short")
        assert not short.is_error, short.output
        assert (await walk.row(walk.player))["hp"] == {"current": 1, "max": 30, "effective_max": maximum}
        walk.events.clear()
        receipt = await walk.command("long")
        assert not receipt.is_error, receipt.output
        row = await walk.row(walk.player)
        assert row["hp"] == {"current": maximum, "max": 30, "effective_max": maximum}
        assert row["maxhp_override"] == -penalty
        assert (await walk.row(other_player))["hp"] == other_hp
        assert walk.events[0]["character"]["hp"] == {"current": maximum, "max": maximum}

    harness.run_sync(check())


def test_failed_hp_projection_rolls_back_the_penalty(harness):
    async def check():
        walk = await RestWalk().setup(harness)
        await walk.pool.execute(
            """UPDATE players SET data=jsonb_set(data, '{divine_favor}',
               '{"patron":"kaelen","level":101,"max":100}'::jsonb) WHERE player_id=$1""",
            walk.player,
        )
        before = await walk.row(walk.player)
        with pytest.raises(ValueError):
            await db_mutations_resurrection.apply_maxhp_override_delta(walk.player, -7)
        assert await walk.row(walk.player) == before

    harness.run_sync(check())
