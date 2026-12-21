from __future__ import annotations

import json
from unittest.mock import AsyncMock, MagicMock

from _combat_end_fixtures import combat_end_mutations, combat_end_queries
from combat._helpers import _call, _ctx_at_resolution, _fake_db_mod, _resolve_deps
from inventory_snapshot_fixture import snapshot_query

import db_mutations_conditions
from combat_end import _end_combat_db, _end_combat_finish, _end_combat_impl
from combat_events import EventSink
from session_data import CombatParticipant, CombatState, SessionData

from ._end_multiplayer_helpers import (
    FakeRng,
    _player_participant,
    _restore_condition_module,  # noqa: F401
    _two_pc_session,
)

_PRIMARY_REVIVAL = {
    "anchor": "anchor_x",
    "revive_hp": 10,
    "death_count": 1,
    "tier": "gentle",
    "attribute": None,
    "attribute_delta": 0,
    "maxhp_override_delta": 0,
    "hollow_killed": False,
    "hollowed_cleared": False,
}


async def _run_outcome(session, cs, outcome, monkeypatch, *, resurrect_return=None):
    import resurrection

    party = AsyncMock(return_value=resurrect_return if resurrect_return is not None else [])
    on_def = AsyncMock(return_value=_PRIMARY_REVIVAL)
    monkeypatch.setattr(resurrection, "resurrect_party_on_defeat", party)
    monkeypatch.setattr(resurrection, "resurrect_on_defeat", on_def)
    db_mutations_conditions.read_player_conditions = AsyncMock(return_value=[])  # type: ignore[assignment]
    db_mutations_conditions.save_player_conditions = AsyncMock()  # type: ignore[assignment]
    mutations = AsyncMock()
    queries = AsyncMock()
    queries.get_players_for_update = AsyncMock(side_effect=lambda ids, **kw: {pid: {"player_id": pid} for pid in ids})
    queries.get_player = AsyncMock(return_value={"player_id": session.player_id, "gold": 0})
    queries.get_player_inventory = AsyncMock(return_value=[])
    queries.get_inventory_snapshot = snapshot_query([])
    end_data = await _end_combat_db(
        session,
        cs,
        outcome,
        mutations=mutations,
        queries=queries,
        quest_queries=queries,
        relationship_queries=queries,
        conn=MagicMock(),
        sink=EventSink(),
        content=MagicMock(),
        pricing=MagicMock(),
        rng=FakeRng(),
    )
    return end_data, mutations, party, on_def


def _finish_outcome(session, cs, outcome, end_data, monkeypatch):
    import gameplay_agent

    factory = MagicMock()
    monkeypatch.setattr(gameplay_agent, "create_gameplay_agent", factory)
    _, payload = _end_combat_finish(session, cs, outcome, end_data)
    summary = factory.call_args.kwargs["chat_ctx"].messages()[0].text_content
    return json.loads(payload), summary


async def test_multi_swing_held_action_drains_and_flee_succeeds(caplog, stub_weapon_catalog):
    ctx = _ctx_at_resolution(enemy_hp=20)
    ctx.userdata.combat_state.reactions_available = {}
    deps = _resolve_deps(damage=3)
    caplog.set_level("ERROR", logger="divineruin.tools")
    await _call(ctx, deps)
    ctx.userdata.combat_state.get_participant("goblin_scout_1").enhancers = ["extra_attack"]

    result = await _call(ctx, deps)

    reason = (
        "held enemy action 'Scimitar' for 'goblin_scout_1' expands to 2 swings; "
        "Beat 3 holds a single swing per window, so swings 2+ would land with no reaction window"
    )
    assert result["packets"] == [{"actor_id": "goblin_scout_1", "resolved": False, "reason": reason}]
    assert ctx.userdata.combat_state.held_actions == []
    matching_logs = [
        record for record in caplog.records if "goblin_scout_1" in record.message and reason in record.message
    ]
    assert len(matching_logs) == 1

    handoff = await _end_combat_impl(
        ctx,
        "fled",
        mutations=combat_end_mutations(),
        queries=combat_end_queries(),
        db_mod=_fake_db_mod(),
    )

    assert isinstance(handoff, tuple)
    assert ctx.userdata.combat_state is None


async def test_fled_abandons_fallen_ally_to_mortaen(monkeypatch):
    session = _two_pc_session()
    cs = CombatState(
        combat_id="c1",
        participants=[
            _player_participant("p1", "Kael", []),  # primary alive
            CombatParticipant(
                id="p2", name="Bren", type="player", initiative=12, hp_current=0, hp_max=20, ac=14, is_fallen=True
            ),
            CombatParticipant(
                id="g1", name="Goblin", type="enemy", initiative=8, hp_current=5, hp_max=7, ac=13
            ),  # alive
        ],
        initiative_order=["p1", "p2", "g1"],
        round_number=2,
        current_turn_index=0,
        location_id="loc1",
    )
    # One down ally (Bren) is collected into the death path, so resurrect_party_on_defeat receives one
    # row and must return one context (strict-zip'd against rows in _end_combat_db).
    end_data, mutations, party, _on_def = await _run_outcome(
        session, cs, "fled", monkeypatch, resurrect_return=[{"anchor": "anchor_x", "revive_hp": 10}]
    )
    hp_calls = [(c.args[0], c.args[1]) for c in mutations.update_player_hp.await_args_list]
    assert end_data["death_context"] is None
    assert ("p2", 1) not in hp_calls  # not stabilized to 1 HP on a flee (fleeing is not winning)
    party.assert_awaited_once()  # the abandoned downed ally dies -> Mortaen, never stranded at 0 HP


async def test_defeat_with_standing_primary_still_resurrects_it(monkeypatch):
    session = _two_pc_session()
    cs = CombatState(
        combat_id="c1",
        participants=[
            _player_participant("p1", "Kael", []),
            CombatParticipant(
                id="p2",
                name="Bren",
                type="player",
                initiative=12,
                hp_current=0,
                hp_max=20,
                ac=14,
                is_fallen=True,
                is_dead=True,
            ),
            CombatParticipant(id="g1", name="Goblin", type="enemy", initiative=8, hp_current=5, hp_max=7, ac=13),
        ],
        initiative_order=["p1", "p2", "g1"],
        round_number=2,
        current_turn_index=0,
        location_id="loc1",
    )
    guest_revival = {**_PRIMARY_REVIVAL, "anchor": "guest_anchor", "revive_hp": 20}
    end_data, _mutations, party, on_def = await _run_outcome(
        session, cs, "defeat", monkeypatch, resurrect_return=[guest_revival]
    )
    party.assert_awaited_once()
    on_def.assert_awaited_once()
    assert end_data["death_context"] == _PRIMARY_REVIVAL

    response, summary = _finish_outcome(session, cs, "defeat", end_data, monkeypatch)
    guest, primary = response["death_contexts"]
    assert guest == {"player_id": "p2", **guest_revival}
    assert primary == {"player_id": "p1", **_PRIMARY_REVIVAL}
    assert "Bren (p2) died. Mortaen returned them at guest_anchor" in summary
    assert "Kael (p1) died. Mortaen returned them at anchor_x" in summary
    assert session.location_id == "anchor_x"


async def test_destroyed_echo_primary_resurrected_even_on_fled(monkeypatch):
    session = _two_pc_session()  # primary p1
    cs = CombatState(
        combat_id="c1",
        participants=[
            CombatParticipant(
                id="p1",
                name="Kael",
                type="temporary_hollowed",
                initiative=15,
                hp_current=0,
                hp_max=20,
                ac=14,
                is_fallen=True,
            ),
            _player_participant("p2", "Bren", []),  # ally alive
            CombatParticipant(id="g1", name="Goblin", type="enemy", initiative=8, hp_current=5, hp_max=7, ac=13),
        ],
        initiative_order=["p1", "p2", "g1"],
        round_number=2,
        current_turn_index=0,
        location_id="loc1",
    )
    end_data, _mutations, party, _on_def = await _run_outcome(
        session, cs, "fled", monkeypatch, resurrect_return=[_PRIMARY_REVIVAL]
    )
    party.assert_awaited_once()  # the destroyed echo-primary returns via Mortaen even on a flee
    assert end_data["death_context"] == _PRIMARY_REVIVAL

    response, summary = _finish_outcome(session, cs, "fled", end_data, monkeypatch)
    assert response["death_contexts"] == [{"player_id": "p1", **_PRIMARY_REVIVAL}]
    assert "Kael (p1) died. Mortaen returned them at anchor_x" in summary


async def test_flee_without_deaths_leaves_summary_unchanged(monkeypatch):
    session = _two_pc_session()
    location_before = session.location_id
    cs = CombatState(
        combat_id="c1",
        participants=[_player_participant("p1", "Kael", []), _player_participant("p2", "Bren", [])],
        initiative_order=["p1", "p2"],
        round_number=2,
        current_turn_index=0,
        location_id=location_before,
    )
    end_data, _mutations, _party, _on_def = await _run_outcome(session, cs, "fled", monkeypatch)
    response, summary = _finish_outcome(session, cs, "fled", end_data, monkeypatch)

    assert response["death_contexts"] == []
    assert end_data["death_context"] is None
    assert session.location_id == location_before
    assert summary == "Combat resolved: fled."


async def test_manual_victory_empty_seat_order_does_not_crash(monkeypatch):
    # concern ab4ced4c2110: a MANUAL end_combat('victory') can bypass _wrap's any_player_standing
    # gate — e.g. a solo primary risen as a temporary_hollowed echo leaves NO player participant, so
    # seat_order is empty. The loot/currency distribution must skip (nobody to receive it), not divide
    # by zero. The echo-primary still resurrects.
    session = SessionData(player_id="p1", location_id="loc1", room=None)  # solo
    cs = CombatState(
        combat_id="c1",
        participants=[
            CombatParticipant(
                id="p1",
                name="Kael",
                type="temporary_hollowed",
                initiative=15,
                hp_current=0,
                hp_max=20,
                ac=14,
                is_fallen=True,
            ),
            # a currency-bearing enemy (no loot_table -> currency only) so currency_silver > 0
            CombatParticipant(
                id="g1",
                name="Goblin",
                type="enemy",
                initiative=8,
                hp_current=0,
                hp_max=7,
                ac=13,
                is_fallen=True,
                category="humanoid",
                tier=2,
                role="standard",
                level=5,
                xp_value=50,
            ),
        ],
        initiative_order=["p1", "g1"],
        round_number=2,
        current_turn_index=0,
        location_id="loc1",
    )
    end_data, _mutations, party, _on_def = await _run_outcome(
        session, cs, "victory", monkeypatch, resurrect_return=[{"anchor": "anchor_x", "revive_hp": 10}]
    )
    assert end_data["primary_loot"] == []
    assert end_data["primary_currency_gold"] == 0
    party.assert_awaited_once()  # the echo-primary still returns via Mortaen
