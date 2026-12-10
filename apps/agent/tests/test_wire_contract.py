"""The shared event fixture anchors both languages; neither side may invent the other publisher or parser shape."""

import json
from collections.abc import Awaitable, Callable
from decimal import Decimal
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import asyncpg
import pytest
from sample_fixtures import (
    _WARRIOR_MILESTONES,
    GUILD_PLAYER,
    _milestones_mod_for,
    fake_location_content,
    make_mock_room,
)

import combat_events
import combat_rewards
import companion_cue_events
import db_session_queries
import event_types
import favor_rules
import hollow_echo
import hollow_echo_events
import resonance_events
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
from hollow_echo import HollowEchoResult
from progression_tools import _award_divine_favor_core, _award_xp_core
from session_data import CompanionState
from spells import Spell
from veil_ward import WardScope

pytestmark = pytest.mark.shipped_pack_pending

FIXTURE_PATH = Path(__file__).resolve().parents[3] / "packages" / "shared" / "fixtures" / "event_wire.json"
FIXTURE = json.loads(FIXTURE_PATH.read_text())


def _captured_wire(pub: AsyncMock) -> dict:
    """Reconstruct the top-level wire object from a captured publish_game_event call.

    publish_game_event(room, event_type, payload, event_bus) flat-merges
    {"type": event_type, **payload} onto the data channel (game_events.py).
    """
    assert pub.await_args is not None, "publish_game_event was never awaited"
    _room, event_type, payload, *_ = pub.await_args.args
    return {"type": event_type, **payload}


def test_fixture_event_types_match_python_constants() -> None:
    assert FIXTURE["events"]["resonance_changed"]["type"] == event_types.RESONANCE_CHANGED
    assert FIXTURE["events"]["hollow_echo_result"]["type"] == event_types.HOLLOW_ECHO_RESULT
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


@pytest.mark.asyncio
async def test_companion_cue_serializes_to_fixture_without_event_bus() -> None:
    expected = FIXTURE["events"]["companion_cue"]
    sd = MagicMock()
    companion = CompanionState(id="companion_sable", name="Sable")

    with patch("companion_cue_events.publish_game_event", new_callable=AsyncMock) as pub:
        await companion_cue_events.publish_companion_cue(sd, companion)

    assert _captured_wire(pub) == expected
    call = pub.await_args
    assert call is not None
    assert call.args == (sd.room, event_types.COMPANION_CUE, {"voice_id": expected["voice_id"]})
    assert call.kwargs == {}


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


def test_fixture_hollow_echo_bands_match_agent_resolver() -> None:
    # The full 7-band vocabulary is the SSOT both lanes assert against: an agent band the
    # mobile union lacks would be silently dropped by the fail-safe. Pin the fixture list to
    # the agent's resolver bands (hollow_echo._BANDS + _BREACH); the TS lane pins it to the
    # mobile HollowEchoBand vocabulary, so a band added on one side without the other goes red.
    agent_bands = {band for _floor, band, _name, _effect in hollow_echo._BANDS}
    agent_bands.add(hollow_echo._BREACH[0])
    assert set(FIXTURE["hollow_echo_bands"]) == agent_bands


@pytest.mark.asyncio
async def test_resonance_changed_serializes_to_fixture() -> None:
    expected = FIXTURE["events"]["resonance_changed"]
    session = MagicMock()
    session.resonance.state = expected["state"]
    session.primary_player_id = expected["caster_id"]
    with patch("resonance_events.publish_game_event", new_callable=AsyncMock) as pub:
        await resonance_events.publish_resonance_changed(session)
    assert _captured_wire(pub) == expected


@pytest.mark.asyncio
async def test_hollow_echo_result_serializes_to_fixture() -> None:
    expected = FIXTURE["events"]["hollow_echo_result"]
    result = HollowEchoResult(band=expected["band"], name="Whisper", effect="x", effective_roll=15)
    session = MagicMock()
    with patch("hollow_echo_events.publish_game_event", new_callable=AsyncMock) as pub:
        await hollow_echo_events.publish_hollow_echo(session, result)
    assert _captured_wire(pub) == expected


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
    """Resonance is per caster; wards are scope-owned."""
    assert "caster_id" not in FIXTURE["events"]["veil_ward_changed"]
    assert "caster_id" in FIXTURE["events"]["resonance_changed"]


async def _core_pending_events() -> dict[str, dict]:
    """Drive _award_xp_core over the fixture's own award (L3 @600xp + 450 -> L5) and return
    the buffered {type: payload} it appended. The core buffers rather than publishes (it runs
    in the caller's transaction), so the wire object is {type, **payload} the same way
    publish_game_event flat-merges it post-commit."""
    expected = FIXTURE["events"]["xp_awarded"]
    player = {**GUILD_PLAYER, "class": "warrior", "level": 3, "xp": expected["new_xp"] - expected["amount"]}
    mutations = MagicMock()
    mutations.update_player_xp = AsyncMock()
    mutations.set_player_flag = AsyncMock()
    pending: list[tuple[str, dict]] = []
    await _award_xp_core(
        player_id=expected["player_id"],
        player=player,
        amount=expected["amount"],
        reason=expected["reason"],
        conn=MagicMock(execute=AsyncMock(), fetch=AsyncMock(return_value=[])),
        pending_events=pending,
        mutations=mutations,
        milestones_mod=_milestones_mod_for(_WARRIOR_MILESTONES, "warrior"),
    )
    return {event_type: {"type": event_type, **payload} for event_type, payload in pending}


@pytest.mark.asyncio
async def test_xp_awarded_serializes_to_fixture() -> None:
    # player_id names the recipient; party-wide XP is filtered by each client.
    wire = await _core_pending_events()
    assert wire[event_types.XP_AWARDED] == FIXTURE["events"]["xp_awarded"]


@pytest.mark.asyncio
async def test_specialization_choice_serializes_to_fixture() -> None:
    wire = await _core_pending_events()
    assert wire[event_types.SPECIALIZATION_CHOICE] == FIXTURE["events"]["specialization_choice"]


@pytest.mark.asyncio
async def test_level_up_carries_the_recipient() -> None:
    wire = await _core_pending_events()
    assert wire[event_types.LEVEL_UP]["player_id"] == FIXTURE["events"]["xp_awarded"]["player_id"]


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


async def _favor_core_pending_events() -> dict[str, dict]:
    """Drive _award_divine_favor_core over the fixture's own grant and return the buffered
    {type: payload}. Like the XP core it buffers rather than publishes, so the wire object is
    {type, **payload} exactly as publish_game_event flat-merges it post-commit."""
    expected = FIXTURE["events"]["divine_favor_changed"]
    activities = MagicMock()
    activities.get_divine_favor = AsyncMock(
        return_value={
            "patron": expected["patron_id"],
            "level": expected["previous_level"],
            "max": expected["max"],
            "last_whisper_level": expected["last_whisper_level"],
        }
    )
    mutations = MagicMock()
    mutations.update_divine_favor = AsyncMock()
    pending: list[tuple[str, dict]] = []
    await _award_divine_favor_core(
        player_id=expected["player_id"],
        amount=expected["amount"],
        reason=expected["reason"],
        conn=MagicMock(),
        pending_events=pending,
        mutations=mutations,
        activities=activities,
    )
    return {event_type: {"type": event_type, **payload} for event_type, payload in pending}


@pytest.mark.asyncio
async def test_divine_favor_changed_serializes_to_fixture() -> None:
    with patch.object(
        favor_rules, "build_divine_favor_changed_payload", wraps=favor_rules.build_divine_favor_changed_payload
    ) as build_payload:
        wire = await _favor_core_pending_events()
    build_payload.assert_called_once()
    assert wire[event_types.DIVINE_FAVOR_CHANGED] == FIXTURE["events"]["divine_favor_changed"]


@pytest.mark.asyncio
async def test_item_acquired_serializes_to_fixture() -> None:
    """Exercise the combat-loot writer because its payload builds the client item card."""
    expected = FIXTURE["events"]["item_acquired"]
    content = MagicMock()
    content.get_item = AsyncMock(
        return_value={
            "id": expected["item_id"],
            "name": expected["name"],
            "description": expected["description"],
            "rarity": expected["rarity"],
        }
    )
    content.get_material_definition = AsyncMock(return_value=None)
    mutations = MagicMock()
    mutations.add_inventory_item = AsyncMock()
    sink = combat_events.EventSink()
    await combat_rewards.distribute_loot(
        [{"item_id": expected["item_id"], "quantity": expected["quantity"], "tainted": False}],
        [expected["player_id"]],
        recipient_id=expected["player_id"],
        mutations=mutations,
        content=content,
        conn=MagicMock(),
        channel=combat_rewards.RewardChannel(sink=sink, room=None),
        item_recipients=[],
    )
    captured = [ev for ev in sink.captured if ev.event_type == event_types.ITEM_ACQUIRED]
    assert len(captured) == 1
    assert {"type": captured[0].event_type, **captured[0].payload} == expected


async def test_patron_wire_uses_projection_and_rejects_malformed_before_delivery():
    import game_events
    from patron_ability_events import snapshot

    initial = FIXTURE["events"]["patron_session_init"]
    player = initial["character"]
    payload = snapshot(player["player_id"], player, initial["patron_revision"])
    room = MagicMock()
    room.isconnected.return_value = True
    room.local_participant.publish_data = AsyncMock()
    bus = MagicMock()
    await game_events.publish_game_event(
        room,
        event_types.PATRON_ABILITIES_UPDATED,
        payload,
        bus,
        destination_identities=[player["player_id"]],
    )
    assert room.local_participant.publish_data.await_args is not None
    assert (
        json.loads(room.local_participant.publish_data.await_args.args[0])
        == FIXTURE["events"]["patron_abilities_updated"]
    )
    assert payload["abilities"] == initial["abilities"]
    room.local_participant.publish_data.reset_mock()
    bus.reset_mock()
    for key, field in (
        ("malformed_patron_snapshot", "spent"),
        ("unknown_tier_patron_snapshot", "tier"),
        ("malformed_patron_revision", "revision"),
    ):
        bad = {k: v for k, v in FIXTURE[key].items() if k != "type"}
        with pytest.raises(ValueError, match=field):
            await game_events.publish_game_event(
                room, event_types.PATRON_ABILITIES_UPDATED, bad, bus, destination_identities=[player["player_id"]]
            )
        room.local_participant.publish_data.assert_not_awaited()
        bus.publish.assert_not_called()

    player = {**player, "patron_gifts": {"veythar_lorekeepers_library": {"spent": True}}}
    await game_events.publish_game_event(
        room,
        event_types.PATRON_ABILITIES_UPDATED,
        snapshot(player["player_id"], player, 1),
        bus,
        destination_identities=[player["player_id"]],
    )
    assert room.local_participant.publish_data.await_args is not None
    assert json.loads(room.local_participant.publish_data.await_args.args[0]) == FIXTURE["patron_spent_snapshot"]


async def test_session_init_builder_publishes_shared_world_state(monkeypatch: pytest.MonkeyPatch) -> None:
    from game_events import publish_game_event

    expected = FIXTURE["events"]["patron_session_init"]
    player = {**expected["character"], "class": "warrior"}
    player_id = player["player_id"]
    locations = fake_location_content(expected["location"])
    expected_location = locations.get_all_locations.return_value[expected["location"]["id"]]
    monkeypatch.setattr(db_session_queries.db_content_queries, "get_location", locations.get_location)
    monkeypatch.setattr(db_session_queries.db_content_queries, "get_all_locations", locations.get_all_locations)
    for owner, name, result in (
        (db_session_queries.db_queries, "get_player_at_patron_revision", (player, expected["patron_revision"])),
        (db_session_queries.db_queries, "get_inventory_snapshot", {}),
        (db_session_queries.db_queries, "get_active_player_quests", []),
        (db_session_queries.db_activity_queries, "get_player_map_progress", {}),
        (db_session_queries.character_spells, "get_known", []),
    ):
        monkeypatch.setattr(owner, name, AsyncMock(return_value=result))

    room = MagicMock()
    room.isconnected.return_value = True
    publish = room.local_participant.publish_data = AsyncMock()
    payload = await db_session_queries.get_session_init_payload(player_id, world_time="morning")
    await publish_game_event(room, event_types.SESSION_INIT, payload, destination_identities=[player_id])

    publish.assert_awaited_once()
    assert publish.await_args is not None
    wire = json.loads(publish.await_args.args[0])
    assert wire["type"] == expected["type"] == event_types.SESSION_INIT
    assert wire["world_state"] == expected["world_state"] == {"time": "morning"}
    assert wire["location"] == expected_location
    assert wire["character"]["player_id"] == player_id
    assert publish.await_args.kwargs["destination_identities"] == [player_id]
