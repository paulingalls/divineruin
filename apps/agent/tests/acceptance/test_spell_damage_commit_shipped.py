# proof-family: combat
"""Shipped content coverage for spell damage commit."""

import pytest
from acceptance._capstone_helpers import _resolve_round
from acceptance._catalog_cutover_helpers import started as started
from acceptance._spell_hostile_condition_helpers import expose_choir
from combat.test_area_spell_recipients import area_party as area_party
from combat.test_spell_damage_lands import load_combat, prepare_spell, saved_player
from combat.test_spell_damage_lands import spell_fight as spell_fight
from voice_condition_fixtures import participant

pytestmark = pytest.mark.pack_acceptance


@pytest.mark.parametrize(
    "spell_id,broken", [("arcane_bolt", "divine_bless"), ("primal_call_lightning", "primal_call_lightning")]
)
async def test_redirected_spell_damage_breaks_real_concentration(started, spell_id, broken, rolls):
    import combat_turn
    import db_mutations_concentration
    from declaration_payloads import AbilityDecl, DefendDecl

    ctx, _ = await started("hollow_choir", player_class="mage")
    await expose_choir(ctx)
    pid = ctx.userdata.player_id
    if spell_id != "arcane_bolt":
        import character_spells

        await prepare_spell(ctx, spell_id)
        await character_spells.record_learned(pid, spell_id, "discovery")
    prior = "divine_bless" if spell_id == "arcane_bolt" else None
    ctx.userdata.concentration.spell_id = prior
    await db_mutations_concentration.update_player_concentration(pid, prior)
    if prior:
        from conditions import apply_condition

        participant(ctx.userdata.combat_state, pid).conditions = apply_condition(
            [], "blessed", source=prior, sustaining_caster_id=pid
        )
    await combat_turn.declare_phase(
        ctx,
        [
            AbilityDecl(kind="ability", actor_id=pid, action=spell_id, targets=["choir_zone"], argument_type=""),
            DefendDecl(reshape=[], kind="defend", actor_id="choir_zone"),
        ],
    )
    script = {20: [20, 1, 15, 1], 4: [3, 3, 3, 3], 6: [4, 4, 4]} if prior else {20: [20, 1, 1, 1], 8: [4, 4]}
    with rolls(script):
        result = await _resolve_round(ctx)
    cast = next(p["cast"] for p in result["packets"] if p["actor_id"] == pid)
    assert cast["damage_result"]["damage"] > 0
    assert cast["damage_result"]["target_id"] == pid
    assert cast["damage_result"]["concentration_broken"] == broken
    assert ctx.userdata.concentration.spell_id is None
    assert (await saved_player(pid))["concentration"]["spell_id"] is None
    saved = await load_combat(ctx.userdata.combat_state.combat_id)
    assert not participant(saved, pid).conditions


async def test_mixed_spell_filters_choir_components_before_one_hp_landing(started, rolls):
    import character_spells
    import combat_turn
    from declaration_payloads import AbilityDecl, DefendDecl

    ctx, _ = await started("hollow_choir", player_class="mage")
    await expose_choir(ctx)
    spell = await prepare_spell(ctx, "divine_flame_strike")
    await character_spells.record_learned(ctx.userdata.player_id, spell.id, "discovery")
    await combat_turn.declare_phase(
        ctx,
        [
            AbilityDecl(
                kind="ability",
                actor_id=ctx.userdata.player_id,
                action=spell.id,
                targets=["choir_zone"],
                argument_type="",
            ),
            DefendDecl(reshape=[], kind="defend", actor_id="choir_zone"),
        ],
    )
    with rolls({20: [20, 20, 1], 6: [1, 2, 1, 2]}):
        result = await _resolve_round(ctx)
    cast = next(p["cast"] for p in result["packets"] if p["actor_id"] == ctx.userdata.player_id)
    damage = cast["damage_result"]
    assert damage["target_id"] == "choir_zone" and damage["damage"] == 6
    assert [(c["damage_type"], c["damage"]) for c in damage["damage_components"]] == [("fire", 0), ("radiant", 6)]
    saved = await load_combat(ctx.userdata.combat_state.combat_id)
    assert participant(saved, "choir_zone").hp_current == 194
