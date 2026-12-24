import json
from unittest.mock import patch

import pytest
from _kismet_fate_fixtures import game_tools
from _mortaen_threshold_fixtures import active, events, fight
from _unbound_path_fixtures import row
from _unbound_path_fixtures import world as world
from test_temp_hp import patch_player

import db_queries
import event_types as E
import rest_tools


async def test_long_rest_rolls_back_pool_clear_before_recipient_update(world):
    pid = world.ids[0]
    location = "fixture_inn"
    session = world.ctx.userdata
    await patch_player(world, temp_hp=6)
    async with fight(
        world, hp=20, max_hp=30, location="fixture_quay", patron="fixture_wickwarden", guest="kaelen", gifts={}
    ) as call:
        await call("end_combat", outcome="fled")
        await patch_player(world, location_id=location)
        session.location_id = location
        recover = game_tools(session, rest_tools.rest)
        before = await row(world, 0), list(events(world))
        lock_increases = rest_tools.lock_increases

        async def fail(player_id, player, *, conn):
            await lock_increases(player_id, player, conn=conn)
            pending = await db_queries.get_player(player_id, conn=conn)
            assert pending is not None and (pending["hp"]["current"], pending["temp_hp"]) == (30, 0)
            raise RuntimeError("injected after rest recovery writes")

        with patch.object(rest_tools, "lock_increases", side_effect=fail):
            with pytest.raises(RuntimeError, match="after rest recovery writes"):
                await recover("rest", rest_type="long", use_song_of_rest=False)
        assert (await row(world, 0), events(world)) == before and active(world) is None

        committed = []

        async def published(data, **kwargs):
            if json.loads(data)["type"] == E.SESSION_INIT:
                observed = await row(world, 0)
                committed.append((kwargs["destination_identities"], observed["hp"]["current"], observed["temp_hp"]))

        session.room.local_participant.publish_data.side_effect = published
        assert (await recover("rest", rest_type="long", use_song_of_rest=False))["rested"]
        assert committed == [([pid], 30, 0)]
