import json
from contextlib import asynccontextmanager
from copy import deepcopy
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sample_fixtures import SAMPLE_PLAYER, make_context, make_mock_room, published_payloads
from test_draethar_inner_fire import _combat_ctx, _invoke, _mocks, _player
from test_kaelen_gift import player
from voice_condition_fixtures import place_actors

import conditions
import event_types as E
from check_resolution_attack import resolve_attack
from check_tools import _check_impl
from combat_damage import apply_attack_result
from session_data import CombatState

# Requires the shipped kaelen_iron_resolve row.
pytestmark = pytest.mark.pack_acceptance


@pytest.mark.parametrize("writer", ["attack", "inner_fire"])
async def test_hp_lowering_writers_trigger_gift(writer):
    ctx = _combat_ctx(hp_current=6 if writer == "inner_fire" else 10)
    ctx.userdata.party.primary.patron_id = "kaelen"
    target = ctx.userdata.combat_state.get_participant("player_1")
    if writer == "inner_fire":
        result = await _invoke(ctx, *_mocks(_player(hp_current=6), roll_total=2))
    else:
        attacker = ctx.userdata.combat_state.get_participant("goblin_1")
        action = {"name": "Claw", "damage": "1d6", "damage_type": "slashing", "properties": []}
        with (
            patch("check_resolution.dice_roll", return_value=SimpleNamespace(total=15)),
            patch("check_resolution_attack.dice_roll", return_value=SimpleNamespace(total=6)),
        ):
            roll = resolve_attack({}, action, target.ac, target.hp_current)
        result = await apply_attack_result(
            ctx.userdata,
            attacker,
            action,
            target,
            roll,
            target.ac,
            mutations=MagicMock(update_player_hp=AsyncMock()),
            queries=MagicMock(
                get_player=AsyncMock(return_value=deepcopy(SAMPLE_PLAYER)),
                get_player_inventory=AsyncMock(return_value=[]),
            ),
            concentration_break_mod=MagicMock(break_concentration_on_damage=AsyncMock(return_value=None)),
            combat_state=ctx.userdata.combat_state,
        )
    target = ctx.userdata.combat_state.get_participant("player_1")
    assert target.hp_current == 4
    assert target.iron_resolve_spent
    assert target.conditions[0]["type"] == "iron_resolve"
    assert result["gift_triggered"] == "Iron Resolve"


def check_context():
    ctx = make_context(party_member_ids=["player_2"])
    ctx.userdata.event_bus = MagicMock()
    rows = {pid: deepcopy(SAMPLE_PLAYER) for pid in ["player_1", "player_2"]}
    for pid, row in rows.items():
        row.update(player_id=pid, conditions=conditions.apply_condition([], "exhausted"))
    guest = player("player_2")
    guest.conditions = conditions.apply_condition(rows["player_2"]["conditions"], "iron_resolve", duration=2)
    ctx.userdata.combat_state = CombatState(
        combat_id="checks", participants=[player(), guest], initiative_order=["player_1", "player_2"]
    )
    place_actors(ctx.userdata.combat_state)
    queries = MagicMock(
        get_player=AsyncMock(side_effect=lambda pid, *, conn=None, for_update=False: rows[pid]),
        get_player_inventory=AsyncMock(return_value=[]),
    )
    queries.get_single_skill_advancement = AsyncMock(
        return_value={"tier": "untrained", "use_counter": 0, "narrative_moment_ready": False}
    )
    return ctx, rows, queries


@pytest.mark.parametrize("surface", ["save", "skill"])
async def test_check_tool_uses_only_guest_iron_resolve_for_saves(surface, monkeypatch):
    from sample_fixtures import make_db_mod

    database, _ = make_db_mod()
    monkeypatch.setattr("db.transaction", database.transaction)
    monkeypatch.setattr("patron_deeds.record_deed", AsyncMock())
    ctx, rows, queries = check_context()
    original = deepcopy(rows)
    args: dict[str, Any] = (
        {"save_type": "wisdom", "dc": 12, "effect_on_fail": "fear"}
        if surface == "save"
        else {"skill": "athletics", "difficulty": "moderate", "context_description": "climb"}
    )
    with (
        ctx.userdata._bind_authenticated_actor("player_2", 1, lambda *_: None),
        patch("check_resolution.dice_roll", return_value=SimpleNamespace(total=10)),
    ):
        boosted = json.loads(
            await _check_impl(
                ctx,
                surface,
                **args,
                queries=queries,
                quest_queries=queries,
                relationship_queries=queries,
                skill_mutations=MagicMock(update_skill_advancement=AsyncMock()),
            )
        )
        ctx.userdata.combat_state.get_participant("player_2").conditions = rows["player_2"]["conditions"]
        clean = json.loads(
            await _check_impl(
                ctx,
                surface,
                **args,
                queries=queries,
                quest_queries=queries,
                relationship_queries=queries,
                skill_mutations=MagicMock(update_skill_advancement=AsyncMock()),
            )
        )
    assert boosted["total"] - clean["total"] == (2 if surface == "save" else 0)
    assert rows == original


@pytest.mark.parametrize("combat", ["absent", "missing_guest", "no_gift"])
async def test_save_without_matching_combat_gift(combat):
    ctx, _rows, queries = check_context()
    with (
        ctx.userdata._bind_authenticated_actor("player_2", 1, lambda *_: None),
        patch("check_resolution.dice_roll", return_value=SimpleNamespace(total=10)),
    ):
        boosted = json.loads(
            await _check_impl(
                ctx,
                "save",
                save_type="wisdom",
                dc=12,
                queries=queries,
                quest_queries=queries,
                relationship_queries=queries,
            )
        )
        if combat == "absent":
            ctx.userdata.combat_state = None
        elif combat == "missing_guest":
            ctx.userdata.combat_state.participants.pop()
        else:
            ctx.userdata.combat_state.get_participant("player_2").conditions = deepcopy(_rows["player_2"]["conditions"])
        clean = json.loads(
            await _check_impl(
                ctx,
                "save",
                save_type="wisdom",
                dc=12,
                queries=queries,
                quest_queries=queries,
                relationship_queries=queries,
            )
        )
    assert boosted["total"] - clean["total"] == 2


@pytest.mark.parametrize("damage", [1, 2])
async def test_inner_fire_surges_reach_hud_before_next_phase(damage):
    ctx = _combat_ctx(hp_current=6, room=make_mock_room())
    ctx.userdata.party.primary.patron_id = "kaelen"
    await _invoke(ctx, *_mocks(_player(hp_current=6), roll_total=damage))
    updates = [event for event in published_payloads(ctx.userdata.room) if event["type"] == E.COMBAT_UI_UPDATE]
    if damage == 1:
        assert updates == []
        return
    assert updates
    rendered = next(p for p in updates[-1]["combatants"] if p["id"] == "player_1")
    assert rendered["hpCurrent"] == 4
    assert rendered["conditions"] == [{"type": "iron_resolve", "source": "kaelen_iron_resolve", "stacks": 1}]


@pytest.mark.parametrize("failure", ["write", "commit"])
async def test_inner_fire_failure_preserves_combat_and_subsequent_save(failure):
    ctx = _combat_ctx(hp_current=6)
    session = ctx.userdata
    place_actors(session.combat_state)
    session.party.primary.patron_id = "kaelen"
    original = session.combat_state
    before = deepcopy(original.to_dict())
    deps = _mocks(_player(hp_current=6), roll_total=2)
    db_mod, _, hp_mut, *_ = deps
    if failure == "write":
        hp_mut.update_player_hp.side_effect = RuntimeError("HP write failed")
    else:
        transaction = db_mod.transaction

        @asynccontextmanager
        async def failed_commit():
            async with transaction() as conn:
                yield conn
                raise RuntimeError("commit failed")

        db_mod.transaction = failed_commit
    queries = MagicMock(
        get_player=AsyncMock(return_value=deepcopy(SAMPLE_PLAYER)),
        get_player_inventory=AsyncMock(return_value=[]),
    )
    with patch("check_resolution.dice_roll", return_value=SimpleNamespace(total=10)):
        clean = json.loads(
            await _check_impl(
                ctx,
                "save",
                save_type="wisdom",
                dc=12,
                queries=queries,
                quest_queries=queries,
                relationship_queries=queries,
            )
        )
        with pytest.raises(RuntimeError, match="failed"):
            await _invoke(ctx, *deps)
        after = json.loads(
            await _check_impl(
                ctx,
                "save",
                save_type="wisdom",
                dc=12,
                queries=queries,
                quest_queries=queries,
                relationship_queries=queries,
            )
        )
    assert session.combat_state is original
    assert original.to_dict() == before
    participant = original.get_participant("player_1")
    assert participant.hp_current == 6
    assert participant.conditions == []
    assert not participant.iron_resolve_spent
    assert "draethar_inner_fire" not in session.combat_state.ability_records
    assert session.resonance.current == 9
    assert hp_mut.save_combat_state.await_count == (1 if failure == "commit" else 0)
    assert after["total"] == clean["total"]
