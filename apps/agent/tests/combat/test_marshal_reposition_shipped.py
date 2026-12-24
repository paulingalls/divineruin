import json
from unittest.mock import patch

import pytest
from acceptance._capstone_helpers import _d20
from acceptance.test_architect_terrain import set_favor
from combat.test_marshal_orders import REPOSITION
from combat.test_marshal_orders import marshal as marshal
from combat.test_marshal_orders import mock_combat_agent_factory as mock_combat_agent_factory
from combat.test_marshal_reposition import battlefield, declare, order, point, start_regenerating
from test_kindra_gift import _live_party
from test_patron_engine_nythera_tidewalker import area
from test_patron_engine_thyra_bramble_wall import SEGMENT, move
from voice_condition_fixtures import participant, spatial_record

import combat_structures

# Authored patron effects and the Choir scene alter movement and turn-start saves.
pytestmark = pytest.mark.pack_acceptance


@pytest.mark.parametrize(("tidewalker", "x", "allowed"), [(False, 10, False), (True, 15, True), (True, 16, False)])
async def test_water_cost_uses_the_recipients_tidewalker(marshal, tidewalker, x, allowed):
    harness = await battlefield(marshal, patrons=(None, "nythera") if tidewalker else ("nythera", None))
    actor, ally, _ = harness.players
    state = await harness.reload()
    assert participant(state, ally).tidewalker is tidewalker
    assert participant(state, actor).tidewalker is not tidewalker
    spatial_record(state)["movement_areas"] = {"crossing": area("water")}
    await harness.persist()
    before = await harness.snapshot()
    if not allowed:
        assert "15 feet" in await declare(harness, order(harness, point(x)), error=True)
        assert await harness.snapshot() == before
        return
    await declare(harness, order(harness, point(x)))
    [receipt] = [p for p in (await harness.command("resolve_phase", {}))["packets"] if p.get("action") == REPOSITION]
    assert receipt["movement_spent_ft"] == x
    assert receipt["destination"] == spatial_record(await harness.reload())["positions"][ally] == point(x)


async def test_new_bramble_wall_fizzles_before_payment_or_cancellation(marshal):
    harness = await battlefield(marshal, patrons=("kismet", None, "thyra"))
    _, ally, wall_actor = harness.players
    lifecycle = _live_party(harness.sd, *harness.players)
    try:
        queued = move(ally, 0, -3)
        await declare(harness, order(harness, point(15)), queued)
        harness.model.commands.append(("activate", {"id": "thyra_bramble_wall", "destination": SEGMENT}))
        with harness.sd._bind_authenticated_actor(wall_actor, 1, lambda *_: None):
            await harness.session.run(user_input="Raise Bramble Wall.")
        activated = list(harness.model.receipts.values())[-1]
        assert activated.name == "activate" and not activated.is_error, activated.output
        wall = json.loads(activated.output)["wall"]["id"]
        _, before_players = await harness.snapshot()
        packets = (await harness.command("resolve_phase", {}))["packets"]
        [receipt] = [p for p in packets if p.get("action") == REPOSITION]
        assert not receipt["resolved"] and receipt["effect_resolution"] == "engine"
        assert "Bramble Wall" in receipt["reason"] and wall in receipt["reason"]
        assert receipt["deducted"] == {"focus": 0, "stamina": 0}
        assert "rally_grant" not in receipt and "cancelled_move" not in receipt
        live, players = await harness.snapshot()
        assert players[0] == before_players[0]
        assert live["spatial"]["positions"][ally] == queued["destination"]
        assert live["pending_declarations"][ally]["destination"] == queued["destination"]
        assert not live["encounter_facts"]["rally_pending"]
        assert all(p.get("action") != REPOSITION for p in await harness.drain())
        assert (await harness.snapshot())[1][0]["stamina"] == before_players[0]["stamina"]
    finally:
        await lifecycle.aclose()


async def test_reposition_climbs_out_and_reports_the_actual_stopping_point(marshal):
    harness = await battlefield(marshal, encounter="hollow_architect")
    _, ally, _ = harness.players
    boss = harness.enemies[0]
    state = await harness.reload()
    spatial_record(state)["positions"][boss] = point(-10)
    await harness.persist()
    floor = dict(kind="open_floor", min=point(-1, -2), max=point(2, 2))
    with patch("check_resolution.dice_roll", return_value=_d20(1)):
        await declare(harness, dict(kind="defend", actor_id=boss, reshape=[floor]))
        await harness.drain()
    state = await harness.reload()
    assert ally in state.family_records["architect"]["pits"]
    combat_structures.add_wall(state, "pit_wall", "Slate wall", point(-3, -5), point(-3, 5))
    await harness.persist()
    before = await harness.snapshot()
    assert "15 feet" in await declare(harness, order(harness, point(20)), error=True)
    assert "blocked by Slate wall" in await declare(harness, order(harness, point(-5)), error=True)
    assert await harness.snapshot() == before
    await declare(harness, order(harness, point(5)))
    [receipt] = [p for p in (await harness.command("resolve_phase", {}))["packets"] if p.get("action") == REPOSITION]
    assert receipt["resolved"] and receipt["left_pit"] and receipt["moved_ft"] == 0
    assert receipt["movement_spent_ft"] == 15 and receipt["deducted"] == {"stamina": 2, "focus": 0}
    assert "climbing out" in receipt["reason"]
    live = await harness.reload()
    assert ally not in live.family_records["architect"]["pits"]
    assert receipt["destination"] == spatial_record(live)["positions"][ally] == point(0)


async def arrange_field(marshal):
    harness = await battlefield(marshal, encounter="hollow_riftbreaker_boss")
    actor, ally, bystander = harness.players
    state = await harness.reload()
    source = participant(state, harness.enemies[0])
    assert source.hollow is not None
    source.hollow["corruption_aura"] = 3
    spatial_record(state)["positions"][source.id] = point(15, 2)
    await set_favor(harness, "kismet", 40)
    await harness.pool.execute(
        """UPDATE players SET data=data || '{"patron_gifts":{"kismet_lucky":{"spent":true}}}'::jsonb
        WHERE player_id=$1""",
        actor,
    )
    await harness.persist()
    return harness, actor, ally, bystander


async def test_cancelled_move_keeps_a_corruption_save_across_reload(marshal):
    harness, actor, ally, bystander = await arrange_field(marshal)
    state = await harness.reload()
    injured = start_regenerating(participant(state, ally))
    await harness.persist()
    lifecycle = _live_party(harness.sd, actor, ally, bystander)
    try:
        await declare(harness, order(harness, point(15)), move(ally, 0, 12))
        with patch("check_resolution.dice_roll", return_value=_d20(20)) as dice:
            first = await harness.command("resolve_phase", {})
            offer = first["fate_offer"]
            assert (offer["roll_kind"], offer["roller_id"]) == ("save", ally)
            live = await harness.reload()
            assert live.ally_continuation["turns"][0] == [ally, None]
            assert ally not in live.pending_declarations
            assert participant(live, ally).hp_current == injured + 1
            resumed = await harness.command(
                "activate", {"id": "kismet_fates_thread", "offer_id": offer["offer_id"], "keep": "original"}
            )
            assert dice.call_count == 1
        packets = first["packets"] + resumed["packets"] + await harness.drain()
        effects = [e for p in packets for e in p.get("turn_start_effects", []) if e.get("actor_id") == ally]
        assert [(e["effect"], e["save_success"]) for e in effects] == [("corruption_field", True)]
        live = await harness.reload()
        assert ally not in live.pending_declarations and spatial_record(live)["positions"][ally] == point(15)
        assert participant(live, ally).hp_current == injured + 1
    finally:
        await lifecycle.aclose()


async def test_undeclared_ally_still_makes_the_corruption_save(marshal):
    harness, actor, ally, bystander = await arrange_field(marshal)
    state = await harness.reload()
    spatial_record(state)["positions"][harness.enemies[0]] = point(0, 2)
    await harness.persist()
    lifecycle = _live_party(harness.sd, actor, ally, bystander)
    try:
        await declare(harness, omit=(ally,))
        with patch("check_resolution.dice_roll", return_value=_d20(20)):
            first = await harness.command("resolve_phase", {})
            offer = first["fate_offer"]
            assert (offer["roll_kind"], offer["roller_id"]) == ("save", ally)
            resumed = await harness.command(
                "activate", {"id": "kismet_fates_thread", "offer_id": offer["offer_id"], "keep": "original"}
            )
        packets = first["packets"] + resumed["packets"] + await harness.drain()
        effects = [e for p in packets for e in p.get("turn_start_effects", []) if e.get("actor_id") == ally]
        assert [(e["effect"], e["save_success"]) for e in effects] == [("corruption_field", True)]
    finally:
        await lifecycle.aclose()


async def test_cancelled_move_keeps_the_choir_turn_start_save(marshal):
    harness = await battlefield(marshal, encounter="hollow_choir")
    _, ally, _ = harness.players
    await declare(harness, order(harness, point(15)), move(ally, 0, 12))
    with patch("check_resolution.dice_roll", return_value=_d20(20)):
        await harness.command("resolve_phase", {})
    live = await harness.reload()
    assert live.family_records.get("choir") is not None
    assert live.family_records["choir"]["aura_receipts"][ally] == live.round_number
    assert ally not in live.pending_declarations
