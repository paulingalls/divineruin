"""The shared event fixture anchors both languages; neither side may invent the other publisher or parser shape."""

import json
from collections.abc import Awaitable, Callable
from decimal import Decimal
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import asyncpg
import pytest
from _wire_contract_fixtures import _captured_wire
from sample_fixtures import make_mock_room

import db_session_queries
import event_types
import veil_ward_events
from check_resolution import SkillCheckResult
from check_resolution_attack import AttackResult
from check_resolution_save import SavingThrowResult
from combat_resolution import DeathSaveResult
from db_mutations_inventory import credit_player_gold, debit_player_gold
from dice import DiceResult
from dice_roll_payloads import (
    build_attack_dice_roll_payload,
    build_death_save_dice_roll_payload,
    build_narrative_dice_roll_payload,
    build_saving_throw_dice_roll_payload,
    build_skill_dice_roll_payload,
)
from game_events import publish_game_event
from spells import Spell
from veil_ward import WardScope

FIXTURE_PATH = Path(__file__).resolve().parents[3] / "packages" / "shared" / "fixtures" / "event_wire.json"

FIXTURE = json.loads(FIXTURE_PATH.read_text())


def test_fixture_event_types_match_python_constants() -> None:
    assert FIXTURE["events"]["veil_ward_changed"]["type"] == event_types.VEIL_WARD_CHANGED
    assert FIXTURE["events"]["xp_awarded"]["type"] == event_types.XP_AWARDED
    assert FIXTURE["events"]["specialization_choice"]["type"] == event_types.SPECIALIZATION_CHOICE
    assert FIXTURE["events"]["divine_favor_changed"]["type"] == event_types.DIVINE_FAVOR_CHANGED
    assert FIXTURE["events"]["item_acquired"]["type"] == event_types.ITEM_ACQUIRED
    assert FIXTURE["events"]["combat_attack_hit"]["type"] == event_types.DICE_ROLL
    assert FIXTURE["events"]["combat_attack_miss"]["type"] == event_types.DICE_ROLL
    assert FIXTURE["events"]["companion_cue"]["type"] == event_types.COMPANION_CUE


@pytest.mark.parametrize("large_balance", [False, True], ids=["fixture-balance", "large-balance"])
@pytest.mark.parametrize(
    ("event_type", "mutation", "direction"),
    [(event_types.CURRENCY_GAINED, credit_player_gold, 1), (event_types.CURRENCY_SPENT, debit_player_gold, -1)],
)
async def test_currency_mutation_serializes_to_fixture(
    dev_db_pool: asyncpg.Pool,
    event_type: str,
    mutation: Callable[..., Awaitable[dict]],
    direction: int,
    large_balance: bool,
) -> None:
    player_id = f"currency_wire_{uuid4().hex}"
    expected = {**FIXTURE["events"][event_type], "player_id": player_id}
    assert expected["type"] == event_type
    amount = Decimal(str(expected["amount"]))
    start = Decimal(str(expected["new_balance"])) - direction * amount
    if large_balance:
        start = Decimal("9007199254740992.03")
        expected["new_balance"] = float(start + direction * amount)
    await dev_db_pool.execute(
        "INSERT INTO players (player_id, data) VALUES ($1, jsonb_build_object('gold', $2::numeric))", player_id, start
    )
    try:
        async with dev_db_pool.acquire() as conn, conn.transaction():
            await conn.fetchval("SELECT player_id FROM players WHERE player_id=$1 FOR UPDATE", player_id)
            payload = await mutation(player_id, amount, source=expected["source"], conn=conn)
        room = make_mock_room()
        await publish_game_event(room, event_type, payload)
        room.local_participant.publish_data.assert_awaited_once()
        packet = json.loads(room.local_participant.publish_data.await_args.args[0])
        balance = await dev_db_pool.fetchval(
            "SELECT (data->>'gold')::numeric FROM players WHERE player_id=$1", player_id
        )
        assert packet["amount"] == float(direction * (balance - start))
        assert packet["new_balance"] == float(balance)
        assert packet == expected
    finally:
        await dev_db_pool.execute("DELETE FROM players WHERE player_id=$1", player_id)


def test_disposition_changed_serializes_to_fixture() -> None:
    from disposition import build_disposition_changed_payload

    expected = FIXTURE["events"]["disposition_changed"]
    payload = build_disposition_changed_payload(
        expected["npc_id"], expected["npc_name"], expected["previous"], expected["new"], expected["reason"]
    )
    assert {"type": event_types.DISPOSITION_CHANGED, **payload} == expected


@pytest.mark.parametrize("fixture_name", ["combat_attack_hit", "combat_attack_miss"])
def test_combat_attack_dice_roll_serializes_to_fixture(fixture_name: str) -> None:
    expected = FIXTURE["events"][fixture_name]
    attack_result = AttackResult(
        hit=expected["success"],
        roll=expected["roll"],
        attack_modifier=expected["modifier"],
        attack_total=expected["total"],
        target_ac=13,
        damage=expected["damage"],
        damage_type="slashing",
        target_hp_remaining=1,
        target_killed=False,
        narrative_hint=expected["narrative"],
        critical_success=expected["critical"],
        dramatic=expected["dramatic"],
        context=expected["context"],
    )
    attacker = MagicMock(name="attacker")
    attacker.name = expected["attacker"]

    payload = build_attack_dice_roll_payload(attacker, attack_result)

    assert {"type": event_types.DICE_ROLL, **payload} == expected


@pytest.mark.parametrize(
    ("fixture", "roll_type", "skill", "face", "modifier", "dc", "success", "dramatic", "context", "fields"),
    [
        ("ordinary_skill_success", "skill_check", "perception", 20, 4, 15, True, True, "natural_20", {}),
        ("ordinary_skill_failure", "skill_check", "perception", 3, 4, 15, False, False, "", {}),
        (
            "deescalation_argument",
            "de_escalate",
            "persuasion",
            16,
            5,
            15,
            True,
            True,
            "de_escalate",
            {"actor": "Kael", "round": 1, "surrendered": 0, "living": 2, "ends_combat": False},
        ),
        ("social_roll", "social_check", "persuasion", 8, 4, 10, False, False, "", {}),
        ("gathering_roll", "gathering_check", "survival", 7, 4, 13, True, False, "", {}),
        ("navigation_roll", "navigation_check", "survival", 1, 3, 14, False, True, "natural_1", {}),
    ],
)
def test_skill_dice_roll_serializes_to_fixture(
    fixture, roll_type, skill, face, modifier, dc, success, dramatic, context, fields
) -> None:
    total = face + modifier
    result = SkillCheckResult(skill, face, modifier, total, dc, total >= dc, total - dc, "")
    payload = build_skill_dice_roll_payload(
        result, roll_type=roll_type, success=success, dramatic=dramatic, context=context, **fields
    )
    assert {"type": event_types.DICE_ROLL, **payload} == FIXTURE["events"][fixture]


def test_other_dice_rolls_serialize_to_fixtures() -> None:
    ordinary = SavingThrowResult("strength", 8, 3, 11, 15, False, -4, "held", "")
    choir = SavingThrowResult("wisdom", 14, 8, 22, 15, True, 7, None, "")
    death = DeathSaveResult(11, True, False, False, 1, 0, False, False, "")
    payloads = {
        "ordinary_save": build_saving_throw_dice_roll_payload(
            ordinary,
            roller_id="player_1",
            roll_type="saving_throw",
            dramatic=ordinary.dramatic,
            context=ordinary.context,
        ),
        "choir_aura_save": build_saving_throw_dice_roll_payload(
            choir,
            roller_id="player_1",
            roll_type="choir_aura",
            actor_id="player_1",
            dc=15,
            concentration_broken=None,
            cue="Lost voices tug at your focus.",
        ),
        "death_save": build_death_save_dice_roll_payload(death, {"bonus": 2}),
        "narrative_roll": build_narrative_dice_roll_payload(DiceResult("4d6kh3-2", [2, 3, 4], [1], 7)),
    }
    for fixture, payload in payloads.items():
        assert {"type": event_types.DICE_ROLL, **payload} == FIXTURE["events"][fixture]


@pytest.mark.asyncio
async def test_veil_ward_changed_serializes_to_fixture() -> None:
    expected = FIXTURE["events"]["veil_ward_changed"]
    ward = {"source": expected["source"], "expires_at": None, "dismissible": True}
    scope = WardScope.location(expected["scope_id"])
    session = MagicMock()
    with patch("veil_ward_events.publish_game_event", new_callable=AsyncMock) as pub:
        await veil_ward_events.publish_veil_ward_changed(session, ward, scope)
    assert _captured_wire(pub) == expected


def test_veil_ward_fixture_carries_no_caster_id() -> None:
    """Wards belong to their scope."""
    assert "caster_id" not in FIXTURE["events"]["veil_ward_changed"]


def test_spell_row_builder_matches_fixture() -> None:
    # The session-init spell row (db_session_queries._enrich_spell_row) is the drift point for the
    # blank-tier bug (82fc): the TS parser coerces a missing spell_tier to "". Pin its keys.
    expected = FIXTURE["spell_row"]
    spell = Spell(
        voice_class="non_area",
        verbal=True,
        hostile=True,
        id=expected["spell_id"],
        name=expected["name"],
        source="arcane",
        spell_tier=expected["spell_tier"],
        focus_cost=expected["focus_cost"],
        mechanics="",
        narration_cue="",
    )
    with patch("db_session_queries.spells.get_spell", return_value=spell):
        row = db_session_queries._enrich_spell_row(expected["spell_id"], is_prepared=expected["is_prepared"])
    assert row == expected
