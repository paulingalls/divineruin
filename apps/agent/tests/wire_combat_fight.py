"""Capture combat and casting packets through the real room publisher."""

import json
from collections.abc import Callable
from unittest.mock import AsyncMock

from acceptance._wild_shape_harness import ABILITY, FORM, declare, enter, player_declaration, prepare
from acceptance._wild_shape_hp_helpers import declare_hit
from acceptance.combat_harness_helpers import pos
from acceptance.gnasher_harness import GnasherHarness
from acceptance.seeds import seed_known_spells
from catalog_fixtures import install_session_catalogs, install_test_catalogs

import combat_spatial
import conditions
import db
import db_mutations_resonance
import event_types as E
from activate_tools import activate
from dice import scripted_rolls


async def capture_fight() -> dict:
    install_session_catalogs()
    install_test_catalogs()
    walk = GnasherHarness()
    try:
        await walk.prepare((9, 9), companion=None, tools=(activate,))
        walk.encounter_id = "bandit_ambush"
        pid, caster = walk.players
        room = walk.sd.room
        assert room is not None
        sends = room.local_participant.publish_data
        assert isinstance(sends, AsyncMock)

        def last(event_type: str, **fields: object) -> str:
            for call in reversed(sends.await_args_list):
                raw = call.args[0]
                packet = json.loads(raw)
                if packet["type"] == event_type and all(packet.get(key) == value for key, value in fields.items()):
                    return raw.decode()
            raise AssertionError(f"Room did not receive {event_type} with {fields}")

        await walk.pool.execute(
            "UPDATE players SET data = data || $2::jsonb WHERE player_id=$1",
            caster,
            json.dumps({"class": "mage", "race": "fennick", "focus": {"current": 45, "max": 45}}),
        )
        await seed_known_spells(walk.pool, caster, ("arcane_fireball", "arcane_spark"))

        await prepare(walk, "druid", 9, focus=16, stamina=10)
        await walk.pool.execute(
            "UPDATE players SET data = data || $2::jsonb WHERE player_id=$1",
            pid,
            json.dumps({"temp_hp": 2, "conditions": initial_conditions()}),
        )
        with scripted_rolls({20: 14}):
            await enter(walk)
        started = last(E.COMBAT_STARTED)
        tracker = last(E.COMBAT_UI_UPDATE)
        actor = (await walk.reload()).get_participant(pid)
        assert actor is not None and actor.temp_hp == 2
        assert next(row for row in json.loads(tracker)["combatants"] if row["id"] == pid)["conditions"] == [
            {"type": "blessed", "stacks": 1, "source": "divine_bless"},
            {"type": "exhausted", "stacks": 2, "source": ""},
            {"type": "hollowed", "stacks": 1, "source": ""},
        ]

        await walk.command("activate", {"id": "veil_ward"})
        ward_on = last(E.VEIL_WARD_CHANGED, active=True)
        await walk.command("activate", {"id": "veil_ward_dismiss"})
        ward_off = last(E.VEIL_WARD_CHANGED, active=False)

        condition, resonance_packet, echo = await cast_into_fight(walk, caster, last)

        await declare(walk, ABILITY, FORM)
        await walk.drain()
        shaped = last(E.COMBAT_UI_UPDATE)
        assert next(row for row in json.loads(shaped)["combatants"] if row["id"] == pid)["wildShape"]["formId"] == FORM

        dice, depleted = await deplete_shape(walk, pid, last)
        await declare(walk, ABILITY, FORM)
        await walk.drain()
        ended = await walk.command("end_combat", {"outcome": "fled"})
        return {
            "playerId": pid,
            "casterId": caster,
            "started": started,
            "tracker": tracker,
            "condition": condition,
            "wardOn": ward_on,
            "wardOff": ward_off,
            "shaped": shaped,
            "dice": dice,
            "depleted": depleted,
            "ended": last(E.COMBAT_ENDED, wild_shape_ended=ended["wild_shape_ended"]),
            "resonance": resonance_packet,
            "echo": echo,
        }
    finally:
        await walk.close()
        await db.close_all()


async def cast_into_fight(walk: GnasherHarness, caster: str, last: Callable[..., str]) -> tuple[str, str, str]:
    state = await walk.reload()
    target = state.get_participant("bandit_captain")
    assert target is not None
    target.hp_current = target.hp_max = 500
    combat_spatial.place(state, walk.players[0], pos(0))
    combat_spatial.place(state, caster, pos(0, 5))
    combat_spatial.place(state, target.id, pos(55))
    await walk.persist()

    async def cast(spell: str) -> dict:
        await player_declaration(
            walk,
            {
                "kind": "ability",
                "actor_id": caster,
                "action": spell,
                "targets": [target.id],
                "argument_type": "",
                "reshape": [],
            },
        )
        with scripted_rolls({20: 18, 4: 2, 6: 3}):
            receipts = await walk.drain()
        return next(receipt["cast"] for receipt in receipts if receipt["actor_id"] == caster)

    await cast("arcane_spark")
    condition = last(E.COMBAT_UI_UPDATE)
    target_row = next(row for row in json.loads(condition)["combatants"] if row["id"] == target.id)
    assert any(effect["type"] == "reactions_suppressed" for effect in target_row["conditions"]), target_row

    for _ in range(8):
        cast_receipt = await cast("arcane_fireball")
        if echo := cast_receipt.get("hollow_echo"):
            resonance = await db_mutations_resonance.read_player_resonance(caster, conn=walk.pool)
            if resonance["state"] != "overreach":
                continue
            return (
                condition,
                last(E.RESONANCE_CHANGED, state=resonance["state"], caster_id=caster),
                last(E.HOLLOW_ECHO_RESULT, band=echo["band"]),
            )
    raise AssertionError("Fireball never reached overreach")


def initial_conditions() -> list[dict]:
    active = conditions.apply_condition([], "blessed", source="divine_bless")
    active = conditions.apply_condition(active, "exhausted")
    active = conditions.apply_condition(active, "exhausted")
    return conditions.apply_condition(active, "hollowed")


async def deplete_shape(walk: GnasherHarness, pid: str, last: Callable[..., str]) -> tuple[str, str]:
    await declare_hit(walk)
    with scripted_rolls({20: 20, 8: 8, 6: 6, 4: 4}):
        receipts = await walk.drain()
    hit = next(receipt for receipt in receipts if receipt["actor_id"] == "bandit_1")
    return last(E.DICE_ROLL, roll=20), last(E.COMBAT_UI_UPDATE, wild_shape_ended=hit["wild_shape_ended"])
