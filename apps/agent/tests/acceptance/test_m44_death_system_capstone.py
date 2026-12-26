# proof-family: combat
"""Inject lethality through the resolver seam; keep persistence, death and resurrection entry points real."""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4

import asyncpg
import pytest
from acceptance.catalog_row_corruption import corrupt_row
from acceptance.play_event_rows import ledger_rows, refuse_ledger_insert
from acceptance.seeds import seed_off_catalog_wilds
from pack_files import selected_combat_world
from sample_fixtures import make_context, make_mock_room

import ability_combat_registry
import combat_end
import combat_init
import combat_phase
import combat_support
import combat_turn
import conditions
import db
import db_mutations
import db_mutations_concentration
import db_mutations_resonance
import db_queries
from check_resolution_attack import AttackResult
from combat_events import EventSink
from kindra_hearthfire_registration import GIFT as HEARTHFIRE
from participant_lifecycle import PartyLifecycle
from rules_engine import XP_FOR_LEVEL
from session_data import CombatParticipant, CombatState
from session_hydration import hydrate_session_state

STARTER_LOCATION = selected_combat_world("fixture_quay", "accord_market_square")


_ATTRS = {
    "strength": 14,
    "dexterity": 12,
    "constitution": 13,
    "intelligence": 11,
    "wisdom": 10,
    "charisma": 8,  # the lowest attribute — where a "lowest"-target death cost lands
}

# The terrain-only `off_catalog_wilds` has no settlement or matching region, so the
# resurrection anchor falls all the way through to tier-4: the seeded `starting_area`-tagged
# location. Pin the concrete id so a future catalog retag can't silently shift the anchor and have
# these tests still pass on the looser `== dc["anchor"]` self-consistency check.
_STARTER_ZONE = STARTER_LOCATION


async def seed_player(pool, player_id: str, **overrides) -> None:
    """Upsert a fully-specified players.data row (the default seed_player lacks death_history /
    conditions / divine_favor). Off-catalog location so the resurrection anchor falls to the
    deterministic starter zone (tier-4)."""
    await seed_off_catalog_wilds(pool)
    data = {
        "player_id": player_id,
        "name": "Capstone Tester",
        "class": "warrior",
        "xp": 0,
        "ac": 14,
        "proficiencies": [],
        "saving_throw_proficiencies": [],
        "equipment": {},
        "gold": 0,
        "speed": 30,
        "level": 5,
        "attributes": dict(_ATTRS),
        "hp": {"current": 0, "max": 40},
        "maxhp_override": 0,
        "location_id": "off_catalog_wilds",
        "death_history": {"count": 0, "costs": []},
    }
    data.update(overrides)
    await pool.execute(
        "INSERT INTO players (player_id, data) VALUES ($1, $2::jsonb) "
        "ON CONFLICT (player_id) DO UPDATE SET data = $2::jsonb",
        player_id,
        json.dumps(data),
    )


def _terminal_state(
    combat_id: str, player: CombatParticipant, enemy: CombatParticipant, location_id: str = "off_catalog_wilds"
) -> CombatState:
    return CombatState(
        combat_id=combat_id,
        participants=[player, enemy],
        initiative_order=[player.id, enemy.id],
        round_number=1,
        current_turn_index=0,
        location_id=location_id,
        beat="wrap",
    )


def overkill_resolver(target: CombatParticipant):
    """A resolve_attack stand-in that lands an instant-death overkill blow (overkill >= hp_max)."""
    result = AttackResult(
        hit=True,
        roll=15,
        attack_modifier=3,
        attack_total=18,
        target_ac=target.ac,
        damage=target.hp_max * 3,
        damage_type="slashing",
        target_hp_remaining=0,
        target_killed=True,
        overkill=target.hp_max * 2,
        narrative_hint="A killing blow.",
    )
    resolver = MagicMock()
    resolver.resolve_attack = MagicMock(return_value=result)
    return resolver


@pytest.fixture
def handoff_factory(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    import gameplay_agent

    factory = MagicMock()
    monkeypatch.setattr(gameplay_agent, "create_gameplay_agent", factory)
    return factory


@pytest.mark.parametrize("outcome", ["fled", "victory"])
async def test_guest_returns_at_own_anchor(reset_db_pool: str, handoff_factory: MagicMock, outcome: str) -> None:
    pool = await db.get_pool()
    host_id, guest_id = f"cap_m44_host_{outcome}", f"cap_m44_guest_{outcome}"
    await seed_player(pool, host_id, hp={"current": 40, "max": 40})
    await seed_player(
        pool,
        guest_id,
        name="Bren",
        hp={"current": 40, "max": 40},
        death_history={"count": 1, "costs": []},
        last_rested_settlement_id="fixture_inn",
        xp=XP_FOR_LEVEL[6] - 1,
    )
    room = make_mock_room()
    room.remote_participants = {pid: SimpleNamespace(identity=pid) for pid in (host_id, guest_id)}
    ctx = make_context(host_id, location_id="off_catalog_wilds", room=room)
    session = ctx.userdata
    host = await db_queries.get_player(host_id, conn=pool)
    assert host is not None
    await hydrate_session_state(session, host)
    lifecycle = PartyLifecycle(
        room,
        session,
        queries=db_queries,
        resonance_mod=db_mutations_resonance,
        concentration_mod=db_mutations_concentration,
    )
    try:
        assert await lifecycle.authorize(guest_id) is not None
        assert isinstance(await combat_init._start_combat_impl(ctx, "hollow_wisp", "A wisp coalesces."), tuple)
        cs = session.combat_state
        assert cs is not None
        guest = cs.get_participant(guest_id)
        assert guest is not None and not guest.is_dead
        enemy = next(p for p in cs.participants if p.type == "enemy")
        async with pool.acquire() as conn, conn.transaction():
            await combat_support._resolve_attack_packet(
                session,
                enemy,
                enemy.action_pool[0],
                guest,
                mutations=db_mutations,
                queries=db_queries,
                resolver=overkill_resolver(guest),
                combat_state=cs,
                conn=conn,
                sink=EventSink(),
            )
        assert guest.is_dead
        if outcome == "victory":
            enemy.hp_current = 0
            enemy.is_fallen = True
        before_death = await db_queries.get_player(guest_id, conn=pool)
        for kind in ("death", "location"):
            async with refuse_ledger_insert(pool, guest_id, kind) as diagnostic:
                with pytest.raises(asyncpg.CheckViolationError, match=diagnostic):
                    await combat_end.end_combat(ctx, outcome)
            assert await db_queries.get_player(guest_id, conn=pool) == before_death
            assert await db_mutations.load_combat_state(cs.combat_id) is not None
            assert not await ledger_rows(pool, guest_id, "death")
        result = await combat_end.end_combat(ctx, outcome)
        assert isinstance(result, tuple)
        assert await ledger_rows(pool, guest_id, "death") == [
            (
                None,
                {
                    "encounter_id": "hollow_wisp",
                    "combat_id": cs.combat_id,
                    "location_id": "off_catalog_wilds",
                    "level": guest.level,
                    "cost_waived": False,
                },
            )
        ]
        summary = handoff_factory.call_args.kwargs["chat_ctx"].messages()[0].text_content
        response = json.loads(result[1])
        revived = await db_queries.get_player(guest_id, conn=pool)
        assert revived is not None
        assert revived["location_id"] == "fixture_inn"
        if outcome == "victory":
            ((_, award),) = await ledger_rows(pool, guest_id, "xp")
            assert award == {
                "source": "combat",
                "amount": revived["xp"] - (XP_FOR_LEVEL[6] - 1),
                "level_before": 5,
                "level_after": 6,
            }
            assert revived["level"] == 6
        else:
            assert revived["hp"]["current"] == 40
        assert revived["death_history"]["count"] == 2
        assert revived["attributes"]["charisma"] == 7
        host = await db_queries.get_player(host_id, conn=pool)
        assert host is not None and host["death_history"]["count"] == 0
        assert session.location_id == host["location_id"] == "off_catalog_wilds"
        assert handoff_factory.call_args.args[1] == "off_catalog_wilds"
        assert response.get("death_contexts") == [
            {
                "player_id": guest_id,
                "anchor": "fixture_inn",
                "revive_hp": revived["hp"]["current"],
                "death_count": 2,
                "tier": "moderate",
                "attribute": "charisma",
                "attribute_delta": -1,
                "maxhp_override_delta": 0,
                "hollow_killed": False,
                "hollowed_cleared": False,
            }
        ]
        death_fact = (
            f"Bren ({guest_id}) died. Mortaen returned them at fixture_inn with {revived['hp']['current']} HP. "
            "Death count 2. Cost tier moderate."
        )
        assert summary is not None and summary.startswith(f"Combat resolved: {outcome}. ")
        assert summary.endswith(death_fact)
        if outcome == "fled":
            assert summary == f"Combat resolved: fled. {death_fact}"
    finally:
        await lifecycle.aclose()


# --- Scenario A: death -> tiered cost -> Mortaen anchor -> persisted history (AC1) ---


@pytest.mark.parametrize(
    ("death_site", "anchor"),
    [("off_catalog_wilds", _STARTER_ZONE), ("fixture_cave", "fixture_inn")],
)
async def test_defeat_applies_tiered_cost_and_revives_at_anchor(
    reset_db_pool: str,
    handoff_factory: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
    set_aethos_clock,
    death_site: str,
    anchor: str,
) -> None:
    pool = await db.get_pool()
    player_id = "cap_m44_a"
    # The next death is the second, which incurs the moderate cost.
    await seed_player(pool, player_id, location_id=death_site, death_history={"count": 1, "costs": []})
    ctx = make_context(player_id, location_id=death_site, room=make_mock_room())

    player = CombatParticipant(
        id=player_id,
        name="Kael",
        type="player",
        initiative=15,
        hp_current=0,
        hp_max=40,
        ac=14,
        is_fallen=True,
        is_dead=True,
    )
    enemy = CombatParticipant(
        id="goblin_a",
        name="Goblin",
        type="enemy",
        initiative=12,
        hp_current=7,
        hp_max=7,
        ac=10,
        xp_value=50,
        is_fallen=True,
    )
    cs = _terminal_state("combat_cap_m44_a", player, enemy, death_site)
    await db_mutations.save_combat_state(cs.combat_id, cs.to_dict(), conn=pool)
    ctx.userdata.combat_state = cs

    if death_site == "fixture_cave":
        set_aethos_clock(18)
        monkeypatch.setenv("CONTENT_CACHE_PREFIX", f"death_anchor:{uuid4().hex}:")
        async with (
            corrupt_row(reset_db_pool, "locations", death_site, "/conditions", {"time_night": {"danger_level": 0}}),
            corrupt_row(reset_db_pool, "locations", anchor, "/requires", {"level_at_least": 20}),
            corrupt_row(reset_db_pool, "locations", anchor, "/blocked_hint", "The road is barred."),
            corrupt_row(reset_db_pool, "locations", anchor, "/open_hint", "The road is clear."),
        ):
            result = await combat_end._end_combat_impl(ctx, "defeat")
    else:
        result = await combat_end._end_combat_impl(ctx, "defeat")
    assert isinstance(result, tuple)
    summary = handoff_factory.call_args.kwargs["chat_ctx"].messages()[0].text_content
    contexts = json.loads(result[1]).get("death_contexts")
    assert (bool(contexts), summary) == (
        True,
        f"Combat resolved: defeat. Kael ({player_id}) died. Mortaen returned them at {anchor} with 40 HP. "
        "Death count 2. Cost tier moderate.",
    )
    (dc,) = contexts
    assert dc["player_id"] == player_id
    assert ctx.userdata.location_id == handoff_factory.call_args.args[1] == anchor
    assert dc["tier"] == "moderate" and dc["death_count"] == 2
    assert dc["attribute_delta"] == -1 and dc["attribute"] is not None

    revived = await db_queries.get_player(player_id, conn=pool)
    assert revived is not None
    assert revived["death_history"]["count"] == 2  # recorded
    assert revived["attributes"][dc["attribute"]] == _ATTRS[dc["attribute"]] - 1  # cost persisted
    assert dc["anchor"] == anchor
    assert revived["location_id"] == dc["anchor"]  # revived at the resolved anchor
    assert revived["hp"]["current"] == dc["revive_hp"]  # clamped to effective max


# --- Scenario B: instant-death + companion auto-stabilize (AC2) ---


async def test_overkill_instant_death_and_companion_auto_stabilizes(reset_db_pool: str) -> None:
    pool = await db.get_pool()
    player_id = "cap_m44_b"
    await seed_player(pool, player_id)
    ctx = make_context(player_id, location_id="off_catalog_wilds", room=make_mock_room())

    player = CombatParticipant(id=player_id, name="Kael", type="player", initiative=15, hp_current=12, hp_max=40, ac=14)
    companion = CombatParticipant(
        id="ally_1",
        name="Sable",
        type="companion",
        initiative=14,
        hp_current=0,
        hp_max=20,
        ac=12,
        is_fallen=True,
        death_save_failures=combat_phase._DEATH_SAVE_LIMIT,
    )
    enemy = CombatParticipant(
        id="goblin_a",
        name="Goblin",
        type="enemy",
        initiative=12,
        hp_current=7,
        hp_max=7,
        ac=10,
        action_pool=[{"name": "Scimitar", "damage": "1d6"}],
    )
    cs = CombatState(
        combat_id="combat_cap_m44_b",
        participants=[player, companion, enemy],
        initiative_order=[player_id, "ally_1", "goblin_a"],
        round_number=1,
        current_turn_index=0,
        location_id="off_catalog_wilds",
        beat="resolution",
    )
    ctx.userdata.combat_state = cs

    assert player.is_dead is False  # pin the pre-attack state so the transition is real, not vacuous
    # The enemy lands an overkill blow on the player -> instant death (the REAL mechanic).
    await combat_support._resolve_attack_packet(
        ctx.userdata,
        enemy,
        enemy.action_pool[0],
        player,
        mutations=db_mutations,
        queries=db_queries,
        resolver=overkill_resolver(player),
        conn=pool,
        sink=EventSink(),
    )
    assert player.is_dead is True

    wrap = combat_phase._wrap(cs)
    assert player_id not in wrap.death_saves_due  # instant-dead skips the death-save grind
    assert companion.death_save_failures == combat_phase._DEATH_SAVE_LIMIT - 1  # auto-stabilized
    assert companion.death_save_successes == combat_phase._STABILIZE_LIMIT
    assert wrap.combat_ended is True and wrap.outcome == "defeat"


# --- Scenario C: party wipe + Mortaen patron (AC3) — the real-PG gap ---


# --- Scenario D: pre-combat Exhausted loads at combat start + survives the death lifecycle (AC4) ---


async def test_precombat_exhausted_loads_then_survives_death(
    reset_db_pool: str, handoff_factory: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    pool = await db.get_pool()
    player_id = "cap_m44_d"
    exhausted = conditions.apply_condition([], "exhausted", source="forced_march")  # 1 stack
    await seed_player(pool, player_id, conditions=exhausted)
    ctx = make_context(player_id, location_id="off_catalog_wilds", room=make_mock_room())

    # Combat START loads the persisted Exhausted onto the player CombatParticipant (AC4 part 1).
    raw = await combat_init._start_combat_impl(ctx, "hollow_wisp", "A hollow wisp coalesces.")
    assert isinstance(raw, tuple)  # hostile encounter -> combat handoff
    cs = ctx.userdata.combat_state
    assert cs is not None
    loaded = cs.get_participant(player_id)
    assert loaded is not None and any(c["type"] == "exhausted" for c in loaded.conditions)

    loaded.hp_current = 0
    loaded.is_fallen = True
    loaded.is_dead = True
    cs.beat = "narration"

    # A terminal ability result makes WRAP rebuild the handoff payload.
    terminal_effects = {HEARTHFIRE: {"zones": [], "heals": []}}
    real_facts = ability_combat_registry.facts

    def with_terminal_effects(state: CombatState, effects: dict, *, terminal: bool = False) -> dict:
        if terminal:
            return terminal_effects
        return real_facts(state, effects)

    monkeypatch.setattr(ability_combat_registry, "facts", with_terminal_effects)
    result = await combat_turn._resolve_phase_impl(ctx)
    assert isinstance(result, tuple)
    response = json.loads(result[1])
    assert response["ability_effects"] == terminal_effects
    (death,) = response["death_contexts"]
    assert death["player_id"] == player_id
    assert death["death_count"] == 1
    assert death["anchor"] == _STARTER_ZONE
    summary = handoff_factory.call_args.kwargs["chat_ctx"].messages()[0].text_content
    assert f"died. Mortaen returned them at {_STARTER_ZONE}" in summary

    revived = await db_queries.get_player(player_id, conn=pool)
    assert revived is not None
    assert revived["location_id"] == _STARTER_ZONE
    assert any(c["type"] == "exhausted" for c in (revived.get("conditions") or []))  # Exhausted survived


# --- Scenario E: Hollowed / Temporary Hollowed full path (added per customer) ---
