# proof-family: combat
"""Resource-preserving refusals at the spell declaration and activation boundaries."""

import pytest
from acceptance._spell_hostile_condition_helpers import add_player, attack, cast_spell, play, set_foe
from acceptance._spell_hostile_condition_helpers import dev_db_pool as dev_db_pool
from acceptance.test_spell_bless_lifecycle import context, ooc_player, swing
from acceptance.test_spell_lasting_buffs import BEACON, PROTECTION, WARD, save_face
from acceptance.test_still_absorption import clock as clock
from acceptance.test_still_paradise_trap import paradise as paradise
from combat.test_spell_damage_lands import saved_player
from combat.test_spell_damage_lands import spell_fight as spell_fight
from livekit.agents import ToolError
from voice_condition_fixtures import participant

import db_mutations
from activate_tools import activate
from party_state import PartyState


@pytest.mark.parametrize("spell", [WARD, BEACON, PROTECTION, "divine_bless"])
@pytest.mark.parametrize("recipient", ["enemy", "missing", "dead"])
async def test_beneficial_spells_refuse_ineligible_recipients(spell_fight, spell, recipient):
    ctx = spell_fight
    caster = ctx.userdata.player_id
    await set_foe(ctx)
    target = {"enemy": "foe", "missing": "missing", "dead": "dead"}[recipient]
    if recipient == "dead":
        target = await add_player(ctx, "warrior")
        state = ctx.userdata.combat_state
        actor = participant(state, target)
        actor.hp_current = 0
        actor.is_fallen = actor.is_dead = True
        await db_mutations.save_combat_state(state.combat_id, state.to_dict())
    before = await saved_player(caster)
    with pytest.raises(ToolError, match=r"requires an ally|Unknown target"):
        await play(ctx, cast_spell(caster, spell, target))
    assert await saved_player(caster) == before


async def test_ward_requires_a_combat_turn(dev_db_pool):
    caster = await ooc_player(WARD)
    before = await saved_player(caster)
    with pytest.raises(ToolError, match="cast in combat with declare_phase"):
        await activate(context(caster), WARD)
    assert await saved_player(caster) == before


@pytest.mark.parametrize("combat", [False, True])
async def test_beacon_refuses_four_without_spending(spell_fight, combat):
    if combat:
        ctx = spell_fight
        caster = ctx.userdata.player_id
        targets = [caster, *[await add_player(ctx, "warrior") for _ in range(3)]]
        await set_foe(ctx)
        await play(ctx, cast_spell(caster, "divine_bless", caster))
    else:
        caster = await ooc_player(BEACON, "divine_bless")
        ctx = context(caster)
        targets = [caster, *[await ooc_player() for _ in range(3)]]
        for pid in targets[1:]:
            ctx.userdata.party.members.append(PartyState.solo(pid).primary)
        await activate(ctx, "divine_bless")
    before = [await saved_player(pid) for pid in targets]
    with pytest.raises(ToolError, match="at most 3"):
        if combat:
            ability = cast_spell(caster, BEACON)
            ability.targets = targets
            await play(ctx, ability)
        else:
            await activate(ctx, BEACON, target_ids=targets)
    assert [await saved_player(pid) for pid in targets] == before
    assert ctx.userdata.concentration.spell_id == "divine_bless"


@pytest.mark.parametrize(
    "spell, attribute, effect", [(BEACON, "wisdom", "resist"), (PROTECTION, "constitution", "hollowed")]
)
async def test_damage_break_removes_buff_without_touching_another_caster(spell_fight, spell, attribute, effect):
    ctx = spell_fight
    caster = ctx.userdata.player_id
    ally = await add_player(ctx, "cleric", ("divine_bless",))
    foe = await set_foe(ctx)
    await play(ctx, cast_spell(caster, spell, ally), cast_spell(ally, "divine_bless", caster))
    buffed = context(ally)
    buffed.userdata.combat_state = ctx.userdata.combat_state
    assert await save_face(buffed, attribute, effect, faces=(5, 17)) == 17
    packets, state = await play(ctx, attack(foe.id, "Short Sword", caster), faces=[17, 1])
    assert swing(packets, foe.id)["concentration_broken"] == spell
    buffed.userdata.combat_state = state
    assert await save_face(buffed, attribute, effect) == 5
    assert (await saved_player(ally))["concentration"]["spell_id"] == "divine_bless"
    assert any(c["type"] == "blessed" for c in participant(state, caster).conditions)
