"""Generated catalog combat through exported LiveKit commands and persisted state."""

import json
from random import Random
from unittest.mock import patch
from uuid import uuid4

import pytest
from acceptance.combat_pack_facts import selected_combat_world
from acceptance.loot_harness import LootHarness
from sample_fixtures import published_payloads

from combat_agent import CombatAgent
from encounter_roles import ROLE_MODIFIERS, derive_role_stats

COMPANION_KAEL = selected_combat_world("fixture_rook", "companion_kael")
COMPANION_SABLE = selected_combat_world("fixture_kite", "companion_sable")
GREYVALE = selected_combat_world("fixture_isle", "greyvale")


@pytest.fixture
def mock_combat_agent_factory():
    return None


@pytest.mark.parametrize(
    "levels,companion,tier,difficulty,headcount,dpr,ceiling,window,selected_tier,hud",
    [
        ((3,), COMPANION_KAEL, None, "standard", 1.75, 6.83 * 1.75, 3, (3, 5), 1, "moderate"),
        ((3,), COMPANION_SABLE, None, "tough", 1.5, 6.83 * 1.5, 4.5, (4, 6), 1, "hard"),
        ((3,), "", None, "standard", 1, 6.83, 3, (3, 5), 1, "moderate"),
        ((3, 7), COMPANION_KAEL, None, "boss", 2.75, 6.83 * 1.75 + 9.59, 7, (5, 7), 2, "hard"),
        ((7,), COMPANION_KAEL, 1, "standard", 1.75, 9.59 * 1.75, 4, (3, 5), 1, "moderate"),
    ],
)
async def test_generated_entry_resume(
    reset_db_pool, levels, companion, tier, difficulty, headcount, dpr, ceiling, window, selected_tier, hud
):
    h = LootHarness()
    try:
        await h.prepare(levels, companion or COMPANION_KAEL)
        if not companion:
            assert h.sd.companion is not None
            h.sd.companion.is_present = False
        templates = await h.pool.fetchval("SELECT count(*) FROM encounter_templates")
        with patch("combat_entry.Random", return_value=Random(0)):
            result = await h.command(
                "enter_mode", {"mode": "combat", "encounter_id": "", "difficulty": difficulty, "tier": tier}
            )
        assert isinstance(h.session.current_agent, CombatAgent)
        state = h.sd.combat_state
        assert state is not None
        enemies = [p for p in state.participants if p.type == "enemy"]
        assert enemies and len({p.id for p in state.participants}) == len(state.participants)
        assert {p.id for p in state.participants if p.type == "player"} == set(h.players)
        assert [p.id for p in state.participants if p.type == "companion"] == ([companion] if companion else [])
        assert {p.role for p in enemies} - {"minion"}
        assert sum(p.role == "boss" for p in enemies) <= 1
        assert sum(ROLE_MODIFIERS[p.role].budget_cost for p in enemies) <= ceiling * headcount / 1.75
        assert window[0] <= sum(p.hp_max for p in enemies) / dpr <= window[1]
        rows = {r["id"]: json.loads(r["data"]) for r in await h.pool.fetch("SELECT id,data FROM creatures")}
        assert any(rows[p.creature_id]["tier"] == selected_tier for p in enemies)
        for p in enemies:
            row = rows[p.creature_id]
            assert GREYVALE in row["regions"] and "forest" in row["terrains"]
            assert row["tier"] in (selected_tier, selected_tier - 1)
            assert (row.get("hollow") or {}).get("class") != "named"
            assert p.hp_max == derive_role_stats(row, p.role)["hp"]
            assert p.loot_table_id == row["loot_table_id"] and p.action_pool
            assert p.catalog_narration == row["narration"] and p.catalog_audio == row["audio"]
        assert state.terrain == "forest"
        assert state.spatial is not None
        assert set(state.spatial["positions"]) == {p.id for p in state.participants}
        assert state.spatial["positions"][h.players[0]] == {"x": 0, "y": 0, "z": 0}
        assert state.spatial["locations"] == state.spatial["zones"] == {}
        assert await h.pool.fetchval("SELECT count(*) FROM encounter_templates") == templates
        assert await h.pool.fetchval("SELECT count(*) FROM combat_instances WHERE combat_id=$1", state.combat_id) == 1
        events = published_payloads(h.sd.room)
        assert next(e for e in events if e["type"] == "combat_started")["difficulty"] == hud
        assert any(e["type"] == "combat_ui_update" for e in events)
        before = state.to_dict()
        with (
            patch("encounter_builder.build_encounter", side_effect=AssertionError("resume rebuilt")),
            patch("db_content_queries.get_encounter_template", side_effect=AssertionError("resume template")),
            patch("db_content_queries.load_creature_enemy", side_effect=AssertionError("resume catalog")),
        ):
            assert (await h.reload()).to_dict() == before
            facts = await h.command("query_info", {"kind": "combat"})
            assert facts
        assert result["combat_id"] == state.combat_id
    finally:
        if hasattr(h, "session"):
            await h.close()


@pytest.mark.parametrize(
    "arguments,message",
    [
        ({"encounter_id": "ruins_mawling_pair", "difficulty": "standard"}, "mutually exclusive"),
        ({"encounter_id": "ruins_mawling_pair", "difficulty": "standard", "tier": 1}, "mutually exclusive"),
        ({"encounter_id": "ruins_mawling_pair", "tier": 1}, "mutually exclusive"),
        ({}, "difficulty"),
        ({"tier": 1}, "difficulty"),
        ({"difficulty": "impossible"}, "difficulty"),
        ({"difficulty": "standard", "tier": 0}, "tier must be 1-4"),
        ({"difficulty": "standard", "tier": 5}, "tier must be 1-4"),
        ({"difficulty": "standard", "tier": 4}, "No candidates"),
    ],
)
async def test_refuses_ambiguous_or_invalid_forms(reset_db_pool, arguments, message):
    h = LootHarness()
    try:
        await h.prepare()
        rows = await h.pool.fetchval("SELECT count(*) FROM combat_instances")
        error = await h.command("enter_mode", {"mode": "combat", "encounter_id": "", **arguments}, error=True)
        assert message in error
        assert h.sd.combat_state is None and not isinstance(h.session.current_agent, CombatAgent)
        assert await h.pool.fetchval("SELECT count(*) FROM combat_instances") == rows
        assert not any(e["type"] == "combat_started" for e in published_payloads(h.sd.room))
    finally:
        await h.close()


@pytest.mark.parametrize("terrain,exists", [(None, False), (None, True), ("not_a_terrain", True)])
async def test_unresolvable_terrain_starts_nothing(reset_db_pool, terrain, exists):
    h = LootHarness()
    location_id = f"generated_bad_{uuid4().hex}"
    try:
        await h.prepare(location=location_id)
        if exists:
            row = {"id": location_id, "region": GREYVALE, "terrain": terrain}
            await h.pool.execute(
                """
                INSERT INTO locations (id, data)
                SELECT $1, data || $2::jsonb FROM locations WHERE id = $3
                """,
                location_id,
                json.dumps(row),
                "fixture_road",
            )
        rows = await h.pool.fetchval("SELECT count(*) FROM combat_instances")
        error = await h.command(
            "enter_mode", {"mode": "combat", "encounter_id": "", "difficulty": "standard"}, error=True
        )
        assert location_id in error
        assert ("terrain" if exists else "not found") in error
        assert h.sd.combat_state is None and not isinstance(h.session.current_agent, CombatAgent)
        assert await h.pool.fetchval("SELECT count(*) FROM combat_instances") == rows
        assert not any(e["type"] == "combat_started" for e in published_payloads(h.sd.room))
    finally:
        await h.close()
        await h.pool.execute("DELETE FROM locations WHERE id=$1", location_id)


@pytest.mark.parametrize(
    "skills,expected",
    [
        ({}, {"stalker_claws": 2, "wolf_fangs": 2}),
        (
            {"survival": "trained"},
            {"stalker_pelt": 1, "stalker_claws": 2, "wolf_pelt": 1, "wolf_fangs": 2, "wolf_meat": 2},
        ),
        (
            {"survival": "expert", "crafting": "expert"},
            {
                "stalker_pelt": 1,
                "stalker_claws": 2,
                "hollow_residue_t1": 1,
                "wolf_pelt": 1,
                "wolf_fangs": 1,
                "wolf_meat": 2,
            },
        ),
    ],
)
async def test_generated_victory_uses_saved_loot_tables_and_gates(reset_db_pool, skills, expected):
    h = LootHarness()
    await h.prepare()
    original = await h.pool.fetchval("SELECT data FROM creatures WHERE id='hollow_shadeling'")
    assert original is not None
    try:
        await h.pool.execute(
            'UPDATE creatures SET data = data || \'{"loot_table_id":"loot_hollow_drift"}\'::jsonb '
            "WHERE id='hollow_shadeling'"
        )
        await h.pool.execute(
            "UPDATE players SET data=jsonb_set(data,'{proficiencies}',$2::jsonb) WHERE player_id=$1",
            h.players[0],
            json.dumps([skill for skill, tier in skills.items() if tier == "trained"]),
        )
        for skill, tier in skills.items():
            if tier == "expert":
                await h.pool.execute(
                    "INSERT INTO skill_advancement (player_id,skill_id,tier) VALUES ($1,$2,$3)",
                    h.players[0],
                    skill,
                    tier,
                )
        # Keep beast harvesting, Hollow residue and humanoid drops in one generated victory.
        with patch("combat_entry.Random", return_value=Random(29316)):
            result = await h.enter({"mode": "combat", "encounter_id": "", "difficulty": "standard"}, Random(1))
        h.roster = result["participants"]
        state = await h.reload()
        enemies = [p for p in state.participants if p.type == "enemy"]
        assert [(p.creature_id, p.role, p.loot_table_id) for p in enemies] == [
            ("thornveld_stalker", "standard", "loot_thornveld_stalker"),
            ("hollow_shadeling", "minion", "loot_hollow_drift"),
            ("grey_wolf", "standard", "loot_grey_wolf"),
            ("bandit", "minion", "loot_bandit"),
        ]
        h.enemies = [p.id for p in enemies]
        await h.victory(Random(1))
        rows = await h.pool.fetch(
            "SELECT player_id,item_id,data,tainted FROM player_inventory WHERE player_id=$1", h.players[0]
        )
        assert {row["item_id"]: json.loads(row["data"])["quantity"] for row in rows} == expected
        assert all(row["player_id"] == h.players[0] for row in rows)
        assert all(row["tainted"] is (row["item_id"] == "hollow_residue_t1") for row in rows)
        from db_queries import get_player

        player = await get_player(h.players[0])
        assert player is not None and player["gold"] == 0
    finally:
        await h.pool.execute("UPDATE creatures SET data=$1::jsonb WHERE id='hollow_shadeling'", original)
        await h.close()


async def test_infeasible_environment_starts_nothing(reset_db_pool):
    h = LootHarness()
    try:
        await h.prepare(location="fixture_crag_pass")
        rows = await h.pool.fetchval("SELECT count(*) FROM combat_instances")
        error = await h.command(
            "enter_mode", {"mode": "combat", "encounter_id": "", "difficulty": "standard", "tier": 3}, error=True
        )
        assert "No fit" in error and "fixture_crags" in error and "mountain" in error
        assert h.sd.combat_state is None and not isinstance(h.session.current_agent, CombatAgent)
        assert await h.pool.fetchval("SELECT count(*) FROM combat_instances") == rows
        assert not any(e["type"] == "combat_started" for e in published_payloads(h.sd.room))
    finally:
        await h.close()


async def test_generated_pool_excludes_scene_only_creatures(reset_db_pool):
    import encounter_builder

    h = LootHarness()
    calls = []
    real_build = encounter_builder.build_encounter

    def spy(*args):
        calls.append(args)
        return real_build(*args)

    try:
        await h.prepare((3,), None)
        scene_only = {"hollowed_scout"}
        raw = await h.pool.fetch("SELECT id FROM creatures WHERE data->'regions' @> $1::jsonb", json.dumps([GREYVALE]))
        assert "hollowed_scout" in {row["id"] for row in raw}
        with (
            patch("encounter_builder.build_encounter", side_effect=spy),
            patch("combat_entry.Random", return_value=Random(0)),
        ):
            await h.command("enter_mode", {"mode": "combat", "encounter_id": "", "difficulty": "standard", "tier": 2})
        catalog, tier, party, environment, difficulty, _ = calls[0]
        assert environment == {"region": GREYVALE, "terrain": "forest"}
        assert {row["id"] for row in catalog} & scene_only == set()
        assert len(catalog) == len(raw) - 1
        for seed in range(50):
            refs = real_build(catalog, tier, party, environment, difficulty, Random(seed))
            assert not {ref["creature_id"] for ref in refs} & scene_only
    finally:
        await h.close()
