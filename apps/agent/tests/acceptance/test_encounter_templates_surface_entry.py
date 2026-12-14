"""Authored encounter discovery through authenticated public tools."""

import json
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest
from acceptance.mawling_harness import MawlingHarness
from acceptance.seeds import location_row
from pack_files import pack_file
from sample_fixtures import published_payloads

import db_content_queries
import db_queries
import event_types as E
from check_resolution import D20Roll
from combat_agent import CombatAgent
from movement_tools import move_player
from scene_tools import get_active_scene_for_context

# Exercises shipped boss locations and authored encounters.
pytestmark = pytest.mark.pack_acceptance


@pytest.fixture
def mock_combat_agent_factory():
    return None


async def listed(h):
    result = await h.command("query_info", {"kind": "creature"})
    assert isinstance(result["creatures"], list)
    entries = result["encounter_templates"]
    assert entries == sorted(entries, key=lambda row: row["id"])
    return {row["id"]: row for row in entries}


async def set_level(conn, pid, n):
    await conn.execute("UPDATE players SET data=jsonb_set(data,'{level}',$2::jsonb) WHERE player_id=$1", pid, str(n))


async def put(conn, table, key, data):
    sql = f"INSERT INTO {table}(id,data) VALUES ($1,$2::jsonb) ON CONFLICT(id) DO UPDATE SET data=excluded.data"
    await conn.execute(sql, key, json.dumps(data))


async def test_party_discovery_to_combat(reset_db_pool):
    h = MawlingHarness()
    try:
        await h.prepare((1, 1), companion=None)
        low = await listed(h)
        assert "shadeling_cluster" in low and "hollowmoth_swarm" not in low
        await set_level(h.pool, h.players[1], 5)
        entries = await listed(h)
        assert "hollowed_scout" not in entries
        swarm = entries["hollowmoth_swarm"]
        template = json.loads(await h.pool.fetchval("SELECT data FROM encounter_templates WHERE id=$1", swarm["id"]))
        species_id = template["enemies"][0]["creature_id"]
        creature = json.loads(await h.pool.fetchval("SELECT data FROM creatures WHERE id=$1", species_id))
        description = creature["narration"]["first_sighting"].split(". ")[0].rstrip(".") + "."
        assert swarm == dict(id=template["id"], difficulty=template["difficulty"], description=description)
        await h.command("enter_mode", {"mode": "combat", "encounter_id": swarm["id"]})
        assert isinstance(h.session.current_agent, CombatAgent)
        state = await h.reload()
        assert state.encounter_id == swarm["id"]
        assert {(p.id, p.creature_id, p.role) for p in state.participants if p.type == "enemy"} == {
            (e["id"], e["creature_id"], e["role"]) for e in template["enemies"]
        }
        starts = [p["encounter_id"] for p in published_payloads(h.sd.room) if p["type"] == E.COMBAT_STARTED]
        assert swarm["id"] in starts
    finally:
        await h.close()


async def test_authored_inventory_and_bindings(reset_db_pool):
    h = MawlingHarness()
    await h.prepare((20,), companion=None)
    async with h.pool.acquire() as conn:
        transaction = conn.transaction()
        await transaction.start()
        try:
            with patch("db.get_pool", AsyncMock(return_value=conn)):
                templates = [json.loads(r["data"]) for r in await conn.fetch("SELECT data FROM encounter_templates")]
                creatures = {r["id"]: json.loads(r["data"]) for r in await conn.fetch("SELECT id,data FROM creatures")}
                bound = {
                    "hollow_patrol_greyvale",
                    "ruins_mawling_pair",
                    "fragment_shadeling",
                    "hollow_still",
                    "hollow_architect",
                    "hollow_choir",
                    "hollowed_scout",
                }
                unbound = {t["id"] for t in templates} - bound
                assert {"hollowmoth_swarm", "hollow_weaver_ambush", "hollow_mawling_pack"} <= unbound
                for index, template in enumerate(templates):
                    species = [creatures[e["creature_id"]] for e in template["enemies"]]
                    regions = set.intersection(*(set(c["regions"]) for c in species))
                    terrains = set.intersection(*(set(c["terrains"]) for c in species))
                    assert regions and terrains
                    loc = "surface_" + template["id"]
                    row = location_row(loc, x=992, y=index, region=sorted(regions)[0], terrain=sorted(terrains)[0])
                    await put(conn, "locations", loc, row)
                    h.sd.location_id = loc
                    await set_level(conn, h.players[0], template["recommended_party_level"])
                    entries = await listed(h)
                    assert (template["id"] in entries) == (template["id"] in unbound)
                h.sd.location_id = "greyvale_wilderness_north"
                await set_level(conn, h.players[0], 20)
                assert "shadeling_cluster" in await listed(h)
                quest = {"stages": [{"completion_conditions": {"encounter": "shadeling_cluster"}}]}
                await put(conn, "quests", "surface_binding", quest)
                assert "shadeling_cluster" not in await listed(h)
                await conn.execute("DELETE FROM quests WHERE id='surface_binding'")
                for text, excluded in [
                    ('hollow_wisp encounter_id="shadeling_cluster_extra"', False),
                    ('encounter_id="shadeling_cluster"', True),
                    ('encounter_id=\\"shadeling_cluster\\"', True),
                ]:
                    await put(conn, "scenes", "surface_binding", {"beats": [{"hint": text}]})
                    entries = await listed(h)
                    assert "hollow_wisp" in entries and ("shadeling_cluster" not in entries) == excluded
                await conn.execute("DELETE FROM scenes WHERE id='surface_binding'")
                mixed = dict(templates[0], id="surface_mixed", recommended_party_level=1)
                mixed["enemies"] = [{"creature_id": "hollow_shadeling"}, {"creature_id": "bandit"}]
                await put(conn, "encounter_templates", mixed["id"], mixed)
                assert "surface_mixed" in await listed(h)
                for field, values in [("terrains", ["city"]), ("regions", ["ashmark"])]:
                    await put(conn, "creatures", "bandit", {**creatures["bandit"], field: values})
                    entries = await listed(h)
                    assert "shadeling_cluster" in entries and "surface_mixed" not in entries
                    await put(conn, "creatures", "bandit", creatures["bandit"])
                mixed["enemies"] = [{"creature_id": "no_such_species"}]
                await put(conn, "encounter_templates", mixed["id"], mixed)
                error = await h.command("query_info", {"kind": "creature"}, error=True)
                assert "surface_mixed" in error and "no_such_species" in error
                await conn.execute("DELETE FROM encounter_templates WHERE id='surface_mixed'")
                sql = "UPDATE encounter_templates SET data=jsonb_set(data,'{recommended_party_level}','20')"
                await conn.execute(sql)
                await set_level(conn, h.players[0], 1)
                assert await listed(h) == {}
        finally:
            await transaction.rollback()
            await h.close()


async def test_shipped_boss_discovery(reset_db_pool, monkeypatch):
    from acceptance._catalog_cutover_helpers import assert_strength

    locations = json.loads((pack_file("locations.json")).read_text())
    front = next(r for r in locations if r["id"] == "ashmark_corrupted_front")
    north = next(r for r in locations if r["id"] == "greyvale_wilderness_north")
    assert north["exits"]["northwest"]["destination"] == front["id"]
    assert front["exits"]["southeast"]["destination"] == north["id"]
    catalog = {r["id"]: r for r in json.loads((pack_file("creatures.json")).read_text())}
    for boss in ("hollow_veilrender_boss", "hollow_knight_boss"):
        h = MawlingHarness()
        try:
            await h.prepare((14, 14), companion=None, location=front["id"])
            discovery = await h.command("query_info", {"kind": "creature"})
            entry = next(r for r in discovery["encounter_templates"] if r["id"] == boss)
            assert entry["recommended_party_size"] == 2
            result = await h.command("enter_mode", {"mode": "combat", "encounter_id": entry["id"]})
            state = await h.reload()
            assert state.encounter_id == boss
            if boss == "hollow_veilrender_boss":
                source = next(p for p in state.participants if p.type == "enemy")
                assert source.regeneration and source.corruption_field
                assert (source.hp_max, source.ac, source.role) == (120, 14, "standard")
                template = json.loads(await h.pool.fetchval("SELECT data FROM encounter_templates WHERE id=$1", boss))
                assert_strength(template, catalog)
                assert {"Reality Crush", "Corruption Pulse"} <= set(
                    next(p for p in result["participants"] if p["id"] == source.id)["actions"]
                )
        finally:
            await h.close()

    monkeypatch.setenv("CONTENT_CACHE_PREFIX", f"choir_discovery_{uuid4().hex}:")
    h = MawlingHarness()
    try:
        await h.prepare((16, 16), companion=None, location=front["id"], tools=(move_player,))
        origin = await h.command("enter_location", {"location_id": front["id"]})
        destination = origin["location"]["exits"]["northeast"]["destination"]
        assert destination == "ashmark_lost_voices"
        assert "hollow_choir" not in await listed(h)
        with patch.object(D20Roll, "roll", lambda self, _rng=None: self.evaluate(20)):
            moved = await h.command(move_player.id, {"destination_id": destination})
        assert moved["moved"] and moved["location"]["id"] == destination
        for pid in h.players:
            player = await db_queries.get_player(pid)
            assert player is not None and player["location_id"] == destination

        location = await db_content_queries.get_location(destination)
        assert location is not None
        description = moved["location"]["description"]
        assert description == location["description"]
        assert description.startswith("Voices call from the ash") and 2 <= description.count(".") <= 4

        receipt = await h.command("enter_location", {"location_id": destination})
        offer = receipt["choir"]
        assert offer and offer["encounter_id"] == "hollow_choir"
        template = await db_content_queries.get_encounter_template(offer["encounter_id"])
        assert template is not None
        assert offer["recommended_party_size"] == template["recommended_party_size"] == 2
        assert offer["entry"] == 'enter_mode(mode="combat", encounter_id="hollow_choir")'
        scene = await db_content_queries.get_scene(location["default_scene"])
        assert scene is not None
        active = get_active_scene_for_context({scene["id"]: scene}, [], location)
        assert active is not None and active == scene
        assert offer["entry"] in active["instructions"]

        await h.command("enter_mode", {"mode": "combat", "encounter_id": offer["encounter_id"]})
        assert isinstance(h.session.current_agent, CombatAgent)
        state = await h.reload()
        assert (state.location_id, state.encounter_id) == (destination, offer["encounter_id"])
        assert any(p.creature_id == "hollow_choir" and p.role == "named" for p in state.participants)
        assert state.family_records.get("choir") is not None and state.family_records["choir"]["phase"] == "search"
        starts = [p["encounter_id"] for p in published_payloads(h.sd.room) if p["type"] == E.COMBAT_STARTED]
        assert offer["encounter_id"] in starts
    finally:
        await h.close()


@pytest.mark.parametrize("kind", ["smoke", "unknown"])
async def test_authored_smoke_at_opportunity_interrupt(reset_db_pool: str, kind: str) -> None:
    from acceptance._capstone_helpers import _d20, _damage_die
    from acceptance._enemy_opportunity_helpers import declare, move, resolve_allies, strikes
    from acceptance.test_architect_fight import pos

    h = MawlingHarness()
    try:
        await h.prepare((6,), companion=None)
        mover = h.players[0]
        h.encounter_id = f"surface_smoke_{kind}"
        h.owns_template = True
        h.enemies = ["bandit"]
        await put(
            h.pool,
            "encounter_templates",
            h.encounter_id,
            {
                "id": h.encounter_id,
                "name": "Roadside ambush",
                "description": "A boot scrapes gravel.",
                "difficulty": "moderate",
                "recommended_party_level": 6,
                "enemies": [{"id": "bandit", "creature_id": "bandit", "role": "standard"}],
                "scene_placement": {
                    "party_start": pos(-3),
                    "companion_start": pos(-3),
                    "actors": {"bandit": pos(0)},
                    "locations": {"smoke_origin": pos(15)},
                    "zones": {"cloud": {"kind": kind, "center_id": "smoke_origin", "radius_ft": 10}},
                },
            },
        )
        command = {"mode": "combat", "encounter_id": h.encounter_id}
        if kind == "unknown":
            count = await h.pool.fetchval("SELECT count(*) FROM combat_instances")
            refusal = await h.command("enter_mode", command, error=True)
            assert "/scene_placement/zones/cloud/kind" in refusal and "'unknown'" in refusal
            assert h.sd.combat_state is None
            assert await h.pool.fetchval("SELECT count(*) FROM combat_instances") == count
            assert all(event["type"] != E.COMBAT_STARTED for event in published_payloads(h.sd.room))
            return

        await h.command("enter_mode", command)
        await h.reload()
        facts = await h.command("query_info", {"kind": "combat"})
        cloud = facts["zones"]["cloud"]
        assert cloud["center"] == pos(15) and cloud["name"] == "Smoke cloud" and cloud["members"] == []
        assert "expires_round" not in cloud
        await declare(h, move(mover, 27))
        with (
            patch("check_resolution.dice_roll", side_effect=map(_d20, [19, 15])) as rolls,
            patch("check_resolution_attack.dice_roll", return_value=_damage_die(4)),
        ):
            (strike,) = strikes(await resolve_allies(h))
        assert strike["interrupt_position"] == pos(5)
        assert rolls.call_count == 2 and strike["roll"] == 15
        await h.drain()
        facts = await h.command("query_info", {"kind": "combat"})
        assert facts["positions"][mover] == pos(27)
        assert facts["zones"]["cloud"] == cloud
    finally:
        await h.close()
