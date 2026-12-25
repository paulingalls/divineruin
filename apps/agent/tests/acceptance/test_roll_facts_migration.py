# proof-family: combat
"""Upgrade held attack rolls whose Seasonal Attunement fact sat flat in attacker data."""

import json
from copy import deepcopy

import asyncpg
import pytest
from _kismet_fate_fixtures import attack, game_tools
from _patron_engine_fixtures import configure
from _unbound_path_fixtures import world as world
from acceptance.migration_fixtures import run_migration
from aethos_clock_fixture import season_clock
from test_encounter_facts_damage import GOBLIN, dice, fight
from test_kindra_gift import _live_party
from voice_condition_fixtures import participant

import architect_scene
import choir_scene
import db_mutations
import db_queries
import still_scene
from activate_tools import activate
from combat_turn import resolve_phase

pytestmark = [pytest.mark.pack_acceptance, pytest.mark.usefixtures("reset_db_pool")]

MIGRATION = "099_roll_facts.sql"
THYRA = {"patron": "thyra", "level": 0, "max": 100}


def flat(image: dict) -> dict:
    old = deepcopy(image)
    held = old_held(old)
    held["season"] = held.pop("roll_facts")["thyra_seasons"]
    return old


def old_held(old: dict) -> dict:
    return old["ally_continuation"]["attack"]["attacker_data"]


async def flags(world) -> dict:
    player = await db_queries.get_player(world.ids[0], conn=world.pool)
    assert player is not None
    return player["flags"]


async def test_migrated_held_attack_keeps_its_season_and_resumes(world):
    async with fight(world, "thyra") as f:
        await configure(world, "thyra", "warrior", level=5, divine_favor=THYRA)
        await configure(world, "kismet", "warrior", index=1, patron_gifts={"kismet_lucky": {"spent": True}})
        lifecycle = _live_party(f.session, f.hero, f.ally)
        try:
            await f.declare(attack(f.hero, GOBLIN))
            with season_clock("summer"), dice(15):
                offer = (await f.call("resolve_phase"))["fate_offer"]
            image = (await f.reload()).to_dict()
            held = image["ally_continuation"]["attack"]["attacker_data"]
            assert held["roll_facts"] == {"thyra_seasons": "summer"} and "season" not in held

            old = flat(image)
            await db_mutations.save_combat_state(f.combat_id, old, conn=world.pool)
            f.session.combat_state = await f.reload()
            with season_clock("autumn"):
                call = game_tools(f.session, activate, resolve_phase)
                choice = {"id": "kismet_fates_thread", "offer_id": offer["offer_id"], "keep": "original"}
                with f.session._bind_authenticated_actor(f.ally, 1, lifecycle.require_authorized):
                    with pytest.raises(ValueError, match=r"season.*099"):
                        await call("activate", **choice)

                scenes = {
                    architect_scene.key("hall"): {"status": "dormant", "snapshot": old},
                    still_scene.key("hall"): {"status": "dormant", "snapshot": old},
                    choir_scene.key("hall"): {"status": "dormant", "owner": {"attacker_data": old_held(old)}},
                }
                for key, receipt in scenes.items():
                    await db_mutations.set_player_flag(world.ids[0], key, json.dumps(receipt))
                await db_mutations.set_player_flag(world.ids[0], "unrelated_flag", json.dumps({"season": "winter"}))
                await run_migration(world.pool, MIGRATION)
                assert (await f.reload()).to_dict() == image
                migrated = await flags(world)
                assert json.loads(migrated[architect_scene.key("hall")])["snapshot"] == image
                assert json.loads(migrated[still_scene.key("hall")])["snapshot"] == image
                assert json.loads(migrated[choir_scene.key("hall")])["owner"]["attacker_data"] == held
                assert json.loads(migrated["unrelated_flag"]) == {"season": "winter"}

                call = game_tools(f.session, activate, resolve_phase)
                with f.session._bind_authenticated_actor(f.ally, 1, lifecycle.require_authorized), dice():
                    result = await call("activate", **choice)
                assert "fate_offer" not in result
                assert participant(await f.reload(), GOBLIN).hp_current == 45
        finally:
            await lifecycle.aclose()


async def test_conflicting_held_attack_refuses_migration(world):
    async with fight(world, "thyra") as f:
        image = f.session.combat_state.to_dict()
        image["ally_continuation"] = {"attack": {"attacker_data": {"season": "summer", "roll_facts": {}}}}
        await db_mutations.save_combat_state(f.combat_id, image, conn=world.pool)
        with pytest.raises(asyncpg.InvalidParameterValueError, match="season and roll_facts"):
            await run_migration(world.pool, MIGRATION)
