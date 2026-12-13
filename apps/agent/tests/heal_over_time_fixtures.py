"""Regeneration assertions shared by the immediate and Fate-held routes."""

from types import SimpleNamespace
from unittest.mock import patch

from _spell_heal_fixtures import REGENERATE
from _zhael_fate_fixtures import game_tools
from acceptance._capstone_helpers import _d20
from test_spell_heal_landing import heal_die, receipt

import db_mutations
from combat_turn import resolve_phase
from conditions import apply_condition
from db_mutations_concentration import update_player_concentration


def regeneration(actor):
    return [c for c in actor.conditions if c["type"] == "regenerating"]


async def cast_in_combat(healer, *, hp=10, maximum=40, state=None, ally: str | None = None) -> str:
    if state is None:
        ally = await healer.add_player(hp=hp, maximum=maximum)
        state = await healer.fight()
    assert ally is not None
    state.get_participant(ally).initiative = state.get_participant(healer.player).initiative + 1
    with heal_die(1, 1, 1, 1):
        cast = await healer.cast(REGENERATE, targets=[ally], combat=True)
    current = min(hp + 19, maximum)
    assert cast["healing_results"] == [receipt(ally, current - hp, current, rolled=19, modifier=0, maximum=maximum)]
    saved = await healer.checkpoint()
    assert regeneration(saved.get_participant(ally)) == [
        {"type": "regenerating", "source": healer.player, "duration": None, "stacks": 1, "ticks_remaining": 600}
    ]
    return ally


async def declare_defend(healer, *actors):
    await healer.command(
        "declare_phase", {"declarations": [{"reshape": [], "kind": "defend", "actor_id": a} for a in actors]}
    )


def effects(packets):
    return [effect for packet in packets for effect in packet.get("turn_start_effects", [])]


async def set_hp(healer, ally, hp):
    target = healer.fight_state.get_participant(ally)
    target.hp_current = hp
    await db_mutations.update_player_hp(ally, hp)
    await healer.save()


async def assert_mawling_regeneration(healer, hp, damage, expected, *, held: bool):
    await healer.prepare(REGENERATE)
    ally = await cast_in_combat(healer)
    state = healer.fight_state
    victim, mawling = state.get_participant(ally), state.get_participant("foe")
    victim.conditions = apply_condition(victim.conditions, "grappled", source=mawling.id)
    mawling.creature_id = "hollow_mawling"
    mawling.turn_start_damage = {"trigger": "grappled_by_source", "damage": "1d6", "damage_type": "necrotic"}
    if held:
        await healer.patch(divine_favor={"patron": "zhael", "level": 40, "max": 100})
        healer.sd.party.primary.patron_id = "zhael"
        healer.sd.member_state(ally).concentration.spell_id = "divine_bless"
        await update_player_concentration(ally, "divine_bless")
    await set_hp(healer, ally, hp)

    await declare_defend(healer, healer.player)
    with (
        patch("combat_turn_start.dice_roll", return_value=SimpleNamespace(total=damage)) as field,
        patch("check_resolution.dice_roll", return_value=_d20(3)) as save,
    ):
        call = game_tools(healer.sd, resolve_phase)
        result = await call("resolve_phase")
        if held:
            assert result["fate_offer"]["roller_id"] == ally
            assert (await healer.read(ally))["hp"]["current"] == 6
            assert not effects(result["packets"])
            healer.sd.combat_state = await healer.checkpoint()
            healer.sd.fate_offer = None
            result = await call("resolve_phase")
        assert field.call_count == 1
        assert save.call_count == int(held)
    tick = next(p for p in result["packets"] if p.get("automatic"))
    assert tick["source_id"] == mawling.id and tick["target_id"] == ally and tick["damage"] == damage
    assert [e["healed"] for e in effects([tick])] == ([1] if expected else [])
    saved = (await healer.checkpoint()).get_participant(ally)
    assert saved.is_fallen == saved.is_dead == (expected == 0)
    assert (await healer.read(ally))["hp"]["current"] == saved.hp_current == expected
