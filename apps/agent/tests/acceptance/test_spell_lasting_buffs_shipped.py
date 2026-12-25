# proof-family: combat
"""Shipped content coverage for spell lasting buffs."""

from unittest.mock import patch

import pytest
from _unbound_path_fixtures import world as world
from acceptance._spell_hostile_condition_helpers import dev_db_pool as dev_db_pool
from acceptance.test_spell_lasting_buffs import BEACON
from combat.test_spell_damage_lands import saved_player
from combat.test_spell_damage_lands import spell_fight as spell_fight

from activate_tools import activate

pytestmark = pytest.mark.pack_acceptance


async def test_beacon_maximizes_verdant_healing_and_a_consumed_potion(dev_db_pool, rolls):
    from _item_heal_fixtures import ItemHealWalk
    from acceptance.seeds import seed_known_spells
    from test_heal_synergies import prepare
    from test_heal_synergies_place import VERDANT

    async with ItemHealWalk(dev_db_pool) as walk:
        caster = walk.player
        ally = await walk.add_player()
        await prepare(walk, caster, favor={"patron": "thyra", "level": 90, "max": 100})
        await seed_known_spells(walk.pool, caster, (BEACON, "primal_healing_touch"))
        await walk.command("activate", {"id": BEACON, "target_id": ally})
        with (
            patch("db_content_queries.get_location_terrain", return_value="forest"),
            rolls({}),
        ):
            cast = await walk.command("activate", {"id": "primal_healing_touch", "target_id": ally})
        heal = cast["healing_results"][0]
        assert (heal["rolled"], heal["modifier"], heal["healed"]) == (8, 3, 15)
        assert heal["synergy_components"] == [{"id": VERDANT, "bonus": 4}]
        assert (await walk.read(ally))["hp"]["current"] == heal["hp_current"]

        await walk.patch_row(ally, hp={"current": 3, "max": 20})
        await walk.put()
        with rolls({}):
            used = await walk.consume(target=ally)
        result = used["healing_results"][0]
        assert (result["rolled"], result["healed"]) == (10, 10)
        assert used["remaining_quantity"] == 1
        assert (await walk.read(ally))["hp"]["current"] == 13


async def test_beacon_ends_before_song_of_rest_rolls(world, rolls):
    from _kismet_fate_fixtures import game_tools
    from acceptance.seeds import seed_known_spells
    from test_orenthel_song_of_rest import song_party

    async with song_party(world, ("orenthel", "kaelen")) as rest:
        host, guest = world.ids
        await seed_known_spells(world.pool, host, (BEACON,))
        await world.pool.execute(
            "UPDATE players SET data=jsonb_set(data,'{focus,current}','12') WHERE player_id=$1", host
        )
        call = game_tools(world.ctx.userdata, activate)
        await call("activate", id=BEACON, target_id=guest)
        with rolls({8: [1, 1], 6: [1, 1]}):
            packet = await rest("rest", rest_type="short", use_song_of_rest=True)
        heals = {entry["player_id"]: entry for entry in packet["song_of_rest"]["healing"]}
        for pid, expected in ((host, (1, 1, 5)), (guest, (1, 1, 5))):
            entry = heals[pid]
            assert (entry["roll"], entry["synergy_components"][0]["bonus"], entry["hp_after"]) == expected
            assert (await saved_player(pid))["hp"]["current"] == expected[2]


async def test_beacon_maximizes_hearthfire_for_its_recipient(world, rolls):
    from _kindra_hearthfire_fixtures import COMPANION, GIFT, hearth, point
    from _mortaen_threshold_fixtures import active, declare, drain
    from acceptance.seeds import seed_known_spells
    from test_patron_engine_valdris import checkpoint

    async with hearth(world) as call:
        caster, ally = world.ids
        await seed_known_spells(world.pool, caster, (BEACON,))
        active(world).spatial["positions"][ally] = point(10)
        await checkpoint(world)
        await declare(
            world,
            call,
            {"kind": "ability", "actor_id": caster, "action": BEACON, "targets": [ally], "argument_type": ""},
        )
        await drain(world, call)
        await call("activate", id=GIFT)
        await declare(world, call)
        with rolls({6: 1}):
            _, result = await drain(world, call)
        assert isinstance(result, dict)
        heals = {entry["target_id"]: entry for entry in result["ability_effects"][GIFT]["heals"]}
        assert (heals[ally]["rolled"], heals[ally]["healed"]) == (6, 6)
        assert (heals[COMPANION]["rolled"], heals[COMPANION]["healed"]) == (1, 1)
        assert (await saved_player(ally))["hp"]["current"] == heals[ally]["hp_current"]
