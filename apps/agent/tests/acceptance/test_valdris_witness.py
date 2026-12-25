# proof-family: combat
"""Witness Shield through real discovery, entry and registered combat commands."""

import json
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from _prompt_render_fixtures import text_instructions
from acceptance._enemy_opportunity_helpers import attack, declare, move
from acceptance.gnasher_harness import GnasherHarness
from acceptance.test_architect_fight import pos
from aethos_clock_fixture import schedule_instant
from quest_fixtures import stored_quest_progress
from voice_condition_fixtures import participant

import db
import db_mutations
import db_queries
from background_process import BackgroundProcess
from combat_agent import CombatAgent, create_combat_agent
from combat_spatial import require_spatial
from combat_state import CombatState
from dice import scripted_rolls

pytestmark = pytest.mark.pack_acceptance

CLAUSE = "valdris_witness_shield"
ACCUSED = "cultist_1"
TESTIMONY = {
    "witness": {"id": "elder_yanna", "name": "Elder Yanna"},
    "accused": [{"id": "cult_leader", "name": "Cult Leader"}, {"id": ACCUSED, "name": "Cultist"}],
}


@asynccontextmanager
async def entered(
    *, location: str = "millhaven", patron: str = "valdris", archetype: str = "guardian", ally: bool = False
) -> AsyncIterator[tuple[GnasherHarness, dict, str]]:
    h = GnasherHarness()
    try:
        await h.prepare((8, 8) if ally else (8,), companion=None, location=location)
        await h.pool.execute(
            "UPDATE players SET data=data || $2::jsonb WHERE player_id=$1",
            h.players[0],
            json.dumps({"class": archetype, "divine_favor": {"patron": patron, "level": 20, "max": 100}}),
        )
        discovery = await h.command("query_info", {"kind": "creature"})
        [entry] = [template for template in discovery["encounter_templates"] if template["id"] == "cult_cell"]
        with patch("combat_agent.create_combat_agent", wraps=create_combat_agent) as factory:
            receipt = await h.command("enter_mode", {"mode": "combat", "encounter_id": entry["id"]})
        assert isinstance(h.session.current_agent, CombatAgent)
        (message,) = factory.call_args.kwargs["chat_ctx"].items
        h.enemies = [p["id"] for p in receipt["participants"] if p["type"] == "enemy"]
        yield h, receipt, message.content[0]
    finally:
        await h.close()


async def strike(
    h: GnasherHarness, bonus: int, *, enemy: str = ACCUSED, opportunity: bool = False, fate_follower: str | None = None
) -> None:
    state = h.sd.combat_state
    assert state is not None
    hero = participant(state, h.players[0])
    cultist = participant(state, enemy)
    positions = require_spatial(state)["positions"]
    positions[hero.id], positions[enemy] = pos(0), pos(5)
    for other in h.enemies:
        if other != enemy:
            positions[other] = pos(-25)
    await h.persist()
    hp = hero.hp_current
    if opportunity:
        await declare(h, move(hero.id, 20))
    else:
        await declare(h, move(hero.id, 0), attack(enemy, hero.id, "Ritual Dagger"))
    dagger = next(action for action in cultist.action_pool if action["name"] == "Ritual Dagger")
    face = hero.ac - dagger["to_hit"]
    assert 1 < face < 20
    with scripted_rolls({20: [face], 4: 3}):
        if fate_follower is None:
            packets = await h.drain()
        else:
            await h.command("resolve_phase", {})
            offer = (await h.command("resolve_phase", {}))["fate_offer"]
            assert (offer["roll_kind"], offer["roller_id"], offer["eligible_followers"]) == (
                "attack",
                enemy,
                [fate_follower],
            )
            await h.reload()
            kept = await h.command("query_info", {"kind": "patron"})
            packets = kept["settled_fate"]["packets"] if "settled_fate" in kept else kept["packets"] + await h.drain()
    strikes = [packet for packet in packets if packet.get("actor_id") == enemy and "attack_total" in packet]
    assert len(strikes) == 1, packets
    [packet] = strikes
    assert bool(packet.get("opportunity_attack")) is opportunity
    assert (packet["attack_total"], packet["target_ac"], packet["hit"]) == (hero.ac, hero.ac + bonus, not bonus)
    assert (packet["valdris_ac_bonus"], packet.get("valdris_ac_clause_id")) == (bonus, CLAUSE if bonus else None)
    assert (packet["damage"] == 0) is bool(bonus)
    saved = participant(await h.reload(), hero.id)
    row = await db_queries.get_player(hero.id, conn=h.pool)
    assert row is not None
    assert (saved.ac, saved.hp_current, row["hp"]["current"]) == (hero.ac, hp - packet["damage"], hp - packet["damage"])


async def witness_shield(_world: SimpleNamespace | None = None, *, set_clock=None) -> None:
    if set_clock is not None:
        set_clock(schedule_instant(19, 59))
    async with entered() as (h, receipt, context):
        profile = (await h.command("query_info", {"kind": "patron"}))["synergy"]
        if set_clock is not None:
            set_clock(schedule_instant(20))
            await h.reload()
        await strike(h, 1)
        persisted = await h.reload()
        checkpoint = persisted.round_checkpoints[-1]["combat"]
        h.sd.combat_state = CombatState.from_dict({**checkpoint, "round_checkpoints": persisted.round_checkpoints})
        await strike(h, 1, opportunity=True)
        assert receipt["testimony"] == TESTIMONY
        assert json.dumps(TESTIMONY) in context
        assert "Witness was present when combat began." in context
        assert "use the Stage for current presence" not in context
        state = await h.reload()
        witness_id = TESTIMONY["witness"]["id"]
        assert witness_id not in {p.id for p in state.participants}
        assert witness_id not in state.initiative_order
        assert witness_id not in require_spatial(state)["positions"]
        assert profile["name"] == "Witness Shield"
        assert [(c["status"], c["implementation_id"]) for c in profile["clauses"]] == [("active", CLAUSE)]


SCENARIOS = {CLAUSE: ("patron_synergy_combat:witness_defense", witness_shield, [()])}


async def test_witness_shield(reset_db_pool: str, set_aethos_clock) -> None:
    await witness_shield(set_clock=set_aethos_clock)


async def test_witness_shield_on_fate_held_attack(reset_db_pool: str, set_aethos_clock) -> None:
    set_aethos_clock(schedule_instant(19, 59))
    async with entered(ally=True) as (h, _, _):
        follower = h.players[1]
        await h.pool.execute(
            "UPDATE players SET data=data || $2::jsonb WHERE player_id=$1",
            follower,
            '{"divine_favor":{"patron":"kismet","level":0,"max":100}}',
        )
        aldric = await h.command("query_info", {"kind": "npc", "target_id": "aldric_hollowed"})
        assert aldric["current_location"]["id"] == "millhaven_inn"
        set_aethos_clock(schedule_instant(20))
        await h.reload()
        lifecycle = SimpleNamespace(is_live=h.players.__contains__)
        with patch.object(h.sd, "multiplayer_owner", SimpleNamespace(lifecycle=lifecycle)):
            await strike(h, 1, fate_follower=follower)


@pytest.mark.parametrize(
    "options,enemy",
    [
        pytest.param({}, "cultist_2", id="not-accused"),
        pytest.param({"location": "millhaven_inn"}, ACCUSED, id="witness-elsewhere"),
        pytest.param({"patron": "kaelen"}, ACCUSED, id="other-patron"),
        pytest.param({"archetype": "warrior"}, ACCUSED, id="other-archetype"),
    ],
)
async def test_witness_shield_eligibility(reset_db_pool: str, options: dict, enemy: str) -> None:
    async with entered(**options) as (h, _, _):
        await strike(h, 0, enemy=enemy)


async def test_witness_arriving_after_combat_entry_stays_ineligible(reset_db_pool: str, set_aethos_clock) -> None:
    set_aethos_clock(schedule_instant(20))
    async with entered() as (h, _, context):
        yanna = await h.command("query_info", {"kind": "npc", "target_id": "elder_yanna"})
        assert yanna["current_location"]["id"] == "yanna_farmhouse"
        set_aethos_clock(schedule_instant(5))
        await h.reload()
        await strike(h, 0)
        assert "Witness was away when combat began." in context


async def test_witness_whereabouts_through_combat_exit(reset_db_pool: str, set_aethos_clock) -> None:
    set_aethos_clock(schedule_instant(19, 59))
    async with entered() as (h, _, _):
        aldric = await h.command("query_info", {"kind": "npc", "target_id": "aldric_hollowed"})
        assert aldric["current_location"]["id"] == "millhaven_inn"
        set_aethos_clock(schedule_instant(20))
        await h.reload()
        quest = "investigate_aldric"
        await db_mutations.set_player_quest(
            h.players[0], quest, await stored_quest_progress(quest, 2, conn=h.pool, status="active"), conn=h.pool
        )
        background = BackgroundProcess(h.session, h.sd)
        await background.refresh_companion_context()
        held = await h.command("query_info", {"kind": "npc", "target_id": "elder_yanna"})
        assert held["current_location"]["id"] == "millhaven" and "returns_at" not in held
        line = next(line for line in text_instructions(h.session.current_agent).splitlines() if "Away:" in line)
        assert "elder_yanna" not in line and "traveling_merchant" in line
        assert "elder_yanna at millhaven about" in text_instructions(h.session.current_agent)
        await h.command("end_combat", {"outcome": "fled"})
        await background.refresh_companion_context()
        away = await h.command("query_info", {"kind": "npc", "target_id": "elder_yanna"})
        assert away["current_location"]["id"] == "yanna_farmhouse"
        assert away["returns_at"] == "tomorrow at 05:00"
        line = next(line for line in text_instructions(h.session.current_agent).splitlines() if "Away:" in line)
        assert "elder_yanna" in line and "yanna_farmhouse" in line and away["returns_at"] in line
        assert "elder_yanna at yanna_farmhouse about" in text_instructions(h.session.current_agent)


async def test_itinerant_witness_stays_through_closing(reset_db_pool: str, set_aethos_clock) -> None:
    pool = await db.get_pool()
    redis = await db.get_redis()
    key = os.environ.get("CONTENT_CACHE_PREFIX", "") + "encounter:cult_cell"
    original = await pool.fetchval("SELECT data FROM encounter_templates WHERE id = 'cult_cell'")
    assert original is not None
    changed = {**json.loads(original), "witness": "traveling_merchant"}
    replace = "UPDATE encounter_templates SET data = $1::jsonb WHERE id = 'cult_cell'"
    await pool.execute(replace, json.dumps(changed))
    await redis.delete(key)
    try:
        set_aethos_clock(schedule_instant(19, 59, day=1))
        async with entered() as (h, receipt, _):
            assert receipt["testimony"]["witness"]["id"] == "traveling_merchant"
            set_aethos_clock(schedule_instant(20, day=1))
            held = await h.command("query_info", {"kind": "npc", "target_id": "traveling_merchant"})
            assert held["current_location"]["id"] == "millhaven" and "returns_at" not in held
    finally:
        await pool.execute(replace, original)
        await redis.delete(key)
