from dataclasses import replace

import pytest

import event_types as E
from caster_state import ConcentrationState
from spell_cast_core import (
    CastEffectFacts,
    CastTargets,
    cast_cost,
    cast_effects,
    echo_roll_count,
    effective_focus_cost,
    gate_cast,
    generated_resonance,
)
from spells import Spell

SPELL = Spell("test_arcane", "Test Arcane", "arcane", "standard", 3, "", "", True, False, {"arcane": 3})
PRIMAL = replace(SPELL, source="primal", resonance_by_source={"primal": 3})


@pytest.mark.parametrize(
    "authored, armed, focus, cost, generated", [(3, False, 10, 3, 3), (3, True, 0, 0, 6), (0, True, 0, 0, 3)]
)
def test_focus_and_wellspring(authored: int, armed: bool, focus: int, cost: int, generated: int) -> None:
    spell = replace(SPELL, focus_cost=authored)
    plan = cast_cost(spell, focus=focus, resonance=0, patron_adjusted_generation=3, wellspring_armed=armed)
    assert plan.focus_cost == effective_focus_cost(authored, wellspring_armed=armed) == cost
    assert (plan.focus_after, plan.focus_saved) == (focus - cost, authored - cost)
    assert (plan.ordinary_generation, plan.generated, plan.new_resonance) == (3, generated, generated)


@pytest.mark.parametrize(
    "race, in_combat, standing, working, generation, expected",
    [
        ("human", False, 7, None, 3, 8),
        (None, False, 7, None, 3, 9),
        ("human", False, 1, None, 2, 2),
        (None, True, 7, None, 3, 10),
        ("human", True, 7, None, 3, 10),
        (None, True, 7, 4, 3, 7),
        (None, True, 7, 0, 3, 3),
    ],
)
def test_decay_and_accrual(
    race: str | None, in_combat: bool, standing: int, working: int | None, generation: int, expected: int
) -> None:
    plan = cast_cost(
        SPELL,
        focus=10,
        resonance=standing,
        race=race,
        human_decay_bonus=1,
        in_combat=in_combat,
        hollow_combat_total=working,
        patron_adjusted_generation=generation,
    )
    assert plan.effective_resonance == plan.new_resonance == expected


@pytest.mark.parametrize("bonus, band, rolls", [(0, "overreach", (18,)), (1, "flickering", ())])
def test_zero_generation_keeps_standing_band(bonus: int, band: str, rolls: tuple[int, ...]) -> None:
    cantrip = replace(SPELL, spell_tier="cantrip", focus_cost=0, resonance_by_source={"arcane": 0})
    assert generated_resonance(cantrip, ward_active=True) == 0
    plan = cast_cost(
        cantrip, focus=0, resonance=9, patron_adjusted_generation=0, wellspring_armed=True, flickering_bonus=bonus
    )
    assert (plan.focus_saved, plan.generated, plan.new_resonance) == (0, 0, None)
    assert (plan.effective_resonance, plan.band) == (9, band)
    facts = CastEffectFacts(cantrip_dice="3d6")
    assert echo_roll_count(plan, facts) == len(rolls)
    result = cast_effects(plan, cantrip, facts, rolls)
    assert result.packet["damage_dice"] == "3d6"
    assert result.packet["resonance_generated"] == 0
    assert result.event_kinds == ((E.PLAY_SOUND, E.HOLLOW_ECHO_RESULT) if rolls else (E.PLAY_SOUND,))
    if rolls:
        assert result.packet["hollow_echo"]["band"] == "nothing"
    else:
        assert "hollow_echo" not in result.packet


@pytest.mark.parametrize("catalog, expected", [({"arcane": 3}, 3), ({"arcane": 0}, 0), ({}, 6)])
def test_catalog_precedes_focus_formula(catalog: dict[str, int], expected: int) -> None:
    assert generated_resonance(replace(SPELL, focus_cost=10, resonance_by_source=catalog)) == expected


@pytest.mark.parametrize(
    "spell, race, terrain, ward, expected",
    [
        (SPELL, "korath", "forest", False, 3),
        (PRIMAL, None, "forest", False, 3),
        (PRIMAL, "korath", "coast", False, 3),
        (PRIMAL, "korath", "forest", False, 2),
        (replace(PRIMAL, focus_cost=25, resonance_by_source={}), "korath", "forest", True, 2),
        (replace(PRIMAL, resonance_by_source={}), None, "forest", False, 1),
        (replace(PRIMAL, resonance_by_source={"primal": 1}), None, "farmland", False, 2),
    ],
)
def test_terrain_and_korath_before_ward(
    spell: Spell, race: str | None, terrain: str, ward: bool, expected: int
) -> None:
    assert generated_resonance(spell, race=race, terrain=terrain, korath_reduction=1, ward_active=ward) == expected


def test_primal_patron_steps_scale_catalog_on_natural_terrain() -> None:
    assert generated_resonance(PRIMAL, terrain="forest", patron_steps=1) == 5
    assert generated_resonance(PRIMAL, terrain="city", patron_steps=1) == 8
    assert generated_resonance(SPELL, terrain="forest", patron_steps=1) == 3


@pytest.mark.parametrize("ward, preview, adjusted, armed, expected", [(False, 5, 0, False, 0), (True, 2, 1, True, 2)])
def test_hollow_before_ward_and_patron_before_wellspring(
    ward: bool, preview: int, adjusted: int, armed: bool, expected: int
) -> None:
    assert generated_resonance(SPELL, hollow_bonus=2, ward_active=ward) == preview
    plan = cast_cost(SPELL, focus=10, resonance=0, patron_adjusted_generation=adjusted, wellspring_armed=armed)
    assert (plan.ordinary_generation, plan.generated) == (adjusted, expected)
    assert plan.new_resonance == (expected or None)


@pytest.mark.parametrize(
    "concentrating, prior, origin, release",
    [(True, None, (None, None), None), (True, "prior", ("fight", 3), "prior"), (False, "prior", (None, None), None)],
)
def test_concentration_change(
    concentrating: bool, prior: str | None, origin: tuple[str | None, int | None], release: str | None
) -> None:
    previous = ConcentrationState(prior, elapsed_seconds=12 if prior else 0)
    plan = cast_cost(
        replace(SPELL, concentration=concentrating),
        focus=10,
        resonance=0,
        concentration=previous,
        combat_id=origin[0],
        round_number=origin[1],
        patron_adjusted_generation=3,
    )
    assert plan.release_spell_id == release
    expected = ConcentrationState(SPELL.id, combat_id=origin[0], started_round=origin[1]) if concentrating else None
    assert plan.concentration == expected
    assert previous == ConcentrationState(prior, elapsed_seconds=12 if prior else 0)


@pytest.mark.parametrize(
    "spell, known, prepared, reason",
    [
        (None, False, True, "Unknown spell: 'test_arcane'"),
        (
            replace(SPELL, reaction_window="on_hit"),
            False,
            False,
            "Test Arcane is cast as a reaction during its open combat window.",
        ),
        (SPELL, False, True, "Test Arcane has no reaction window."),
        (SPELL, False, False, "test_arcane isn't a spell you know"),
        (SPELL, True, False, "Test Arcane costs Focus but you have no Focus pool."),
    ],
    ids=["unknown", "ordinary-reaction", "prepared-ordinary", "not-known", "missing-focus"],
)
def test_cast_admission_order(spell: Spell | None, known: bool, prepared: bool, reason: str) -> None:
    player = {} if known else {"focus": {"current": 2}}
    ids = {SPELL.id} if known else set()
    assert gate_cast(player, ids, SPELL.id, spell, prepared_reaction=prepared) == reason


@pytest.mark.parametrize(
    "cost, focus, gift, reason",
    [
        (3, {}, None, "Test Arcane costs Focus but you have no Focus pool."),
        (3, {"max": 10}, None, "Test Arcane costs Focus but you have no Focus pool."),
        (3, {"current": 2}, {"spent": False}, "Not enough Focus for Test Arcane: costs 3, you have 2."),
        (3, {"current": 3}, None, None),
        (0, {}, None, None),
        (3, {}, {"spent": False, "armed": True}, None),
        (3, {"current": 0}, {"spent": False, "armed": True}, None),
    ],
    ids=["empty", "no-current", "short", "exact", "free", "armed-no-pool", "armed-empty-pool"],
)
def test_cast_focus(cost: int, focus: dict, gift: dict | None, reason: str | None) -> None:
    spell = replace(SPELL, focus_cost=cost)
    player: dict = {"class": "skirmisher", "level": 1, "focus": focus}
    if gift is not None:
        player["patron_gifts"] = {"veythar_wellspring_echo": gift}
    assert gate_cast(player, {spell.id}, spell.id, spell) == (spell if reason is None else reason)


@pytest.mark.parametrize("value", ["bad id!", "drop;table", "a.b", "", "a" * 129])
@pytest.mark.parametrize("in_list", [False, True], ids=["singular", "list"])
def test_rejects_invalid_target_before_catalog(value: str, in_list: bool) -> None:
    targets = CastTargets("caster", None if in_list else value, [value] if in_list else None, {})
    assert gate_cast({}, set(), SPELL.id, None, targets=targets) == f"Invalid target_id: '{value[:64]}'"


@pytest.mark.parametrize("target_id", ["ally_2", "altar_object", "blast_area_a3", "goblin-1", "a" * 128])
def test_non_revival_needs_no_target_row(target_id: str) -> None:
    player = {"focus": {"current": 3}, "hollow_killed": True}
    targets = CastTargets("caster", target_id, None, {})
    assert gate_cast(player, {SPELL.id}, SPELL.id, SPELL, targets=targets) == SPELL


REVIVAL = replace(SPELL, id="divine_revivify", source="divine")
HOLLOW_REFUSAL = "divine_revivify cannot reach the corpse — it is Hollow-killed."


@pytest.mark.parametrize(
    "target_id, hollow_caster, rows, reason",
    [
        ("ally", False, {}, "Unknown target: ally"),
        ("ally", False, {"ally": {"hollow_killed": True}}, HOLLOW_REFUSAL),
        ("ally", True, {"ally": {"hollow_killed": False}}, None),
        (None, True, {}, HOLLOW_REFUSAL),
        ("caster", True, {}, HOLLOW_REFUSAL),
        (None, False, {}, None),
        ("caster", False, {}, None),
    ],
    ids=[
        "missing",
        "other-hollow",
        "other-living",
        "implicit-hollow",
        "explicit-hollow",
        "implicit-living",
        "explicit-living",
    ],
)
def test_revival_checks_the_recipient(
    target_id: str | None, hollow_caster: bool, rows: dict, reason: str | None
) -> None:
    player: dict = {"focus": {"current": 3}}
    if hollow_caster:
        player["hollow_killed"] = True
    targets = CastTargets("caster", target_id, None, rows)
    assert gate_cast(player, {REVIVAL.id}, REVIVAL.id, REVIVAL, targets=targets) == (
        REVIVAL if reason is None else reason
    )


def test_revival_prevalidation_and_focus_precedence() -> None:
    player = {"focus": {"current": 3}, "hollow_killed": True}
    assert gate_cast(player, {REVIVAL.id}, REVIVAL.id, REVIVAL) == REVIVAL
    targets = CastTargets("caster", "missing", None, {})
    assert gate_cast({}, {REVIVAL.id}, REVIVAL.id, REVIVAL, targets=targets) == (
        "Test Arcane costs Focus but you have no Focus pool."
    )


def test_prepared_reaction_is_castable() -> None:
    spell = replace(SPELL, focus_cost=0, reaction_window="on_hit")
    assert gate_cast({}, {spell.id}, spell.id, spell, prepared_reaction=True) == spell


@pytest.mark.parametrize(
    "ward, suppress, generated, state, modifiers, sound, events",
    [
        pytest.param(
            False, False, 6, "flickering", (1, 0), "spell_fire", (E.PLAY_SOUND, E.RESONANCE_CHANGED), id="generated"
        ),
        pytest.param(True, True, 3, "stable", (-1, -1), "ward_break", (E.PLAY_SOUND,), id="warded-and-suppressed"),
    ],
)
def test_effect_packet(
    ward: bool,
    suppress: bool,
    generated: int,
    state: str,
    modifiers: tuple[int, int],
    sound: str,
    events: tuple[str, ...],
) -> None:
    spell = replace(
        SPELL,
        narration_cue="A surge snaps outward.",
        audio_cue="SFX-001",
        mechanics="Deals force damage.",
        resonance_by_source={"arcane": 6},
        sound_id=sound,
    )
    plan = cast_cost(
        spell, focus=10, resonance=0, patron_adjusted_generation=generated_resonance(spell, ward_active=ward)
    )
    riders = (
        {}
        if ward
        else {
            "damage_type_override": "fire",
            "turn_undead_dc_bonus": {"id": "valdris_absolute_authority", "name": "Absolute Authority", "bonus": 1},
            "spell_attack_bonus": {"id": "nythera_saltwind_casting", "name": "Saltwind Casting", "bonus": 2},
        }
    )
    facts = CastEffectFacts(ward_active=ward, suppress_resonance_changed=suppress, riders=riders, vaelti_advantage=True)
    assert echo_roll_count(plan, facts) == 0
    result = cast_effects(plan, spell, facts, ())
    assert result.packet == {
        "narration_cue": "A surge snaps outward.",
        "audio_cue": "SFX-001",
        "effect": "Deals force damage.",
        "state": state,
        "resonance_generated": generated,
        "resonance_modifiers": dict(zip(("damage_dice", "dc"), modifiers, strict=True)),
        "ward_active": ward,
        **riders,
    }
    assert result.sound_payload == {"sound_name": sound}
    assert result.event_kinds == events
    assert result.echo_candidates == ()


@pytest.mark.parametrize(
    "total, ward, vaelti, choice, rolls, bands",
    [
        pytest.param(9, False, False, False, (1,), ("breach",), id="breach"),
        pytest.param(9, False, False, False, (12,), ("veil_scar",), id="unwarded"),
        pytest.param(9, True, False, False, (12,), ("whisper",), id="warded"),
        pytest.param(12, True, False, False, (12,), ("veil_scar",), id="high-warded"),
        pytest.param(15, True, False, False, (12,), ("sympathetic",), id="highest-warded"),
        pytest.param(9, False, True, False, (1, 18), ("nothing",), id="vaelti-second"),
        pytest.param(9, False, True, False, (18, 1), ("nothing",), id="vaelti-first"),
        pytest.param(9, False, False, True, (1, 18), ("breach", "nothing"), id="zhael"),
        pytest.param(9, False, True, True, (18, 1), ("nothing", "breach"), id="vaelti-and-zhael"),
    ],
)
def test_effect_echo(
    total: int, ward: bool, vaelti: bool, choice: bool, rolls: tuple[int, ...], bands: tuple[str, ...]
) -> None:
    plan = cast_cost(SPELL, focus=10, resonance=total - 3, patron_adjusted_generation=3, in_combat=True)
    rows = ({"kind": "echo_roll_choice", "value": 2},) if choice else ()
    facts = CastEffectFacts(ward_active=ward, vaelti_advantage=vaelti, patron_rows=rows)
    assert echo_roll_count(plan, facts) == len(rolls)
    result = cast_effects(plan, SPELL, facts, rolls)
    assert tuple(echo.band for echo in result.echo_candidates) == bands
    events = [E.PLAY_SOUND, E.RESONANCE_CHANGED]
    if vaelti:
        events.append(E.VAELTI_ECHO_WARNING)
    if choice:
        assert "hollow_echo" not in result.packet
    else:
        echo = result.echo_candidates[0]
        assert result.packet["hollow_echo"] == {"band": bands[0], "name": echo.name, "effect": echo.effect}
        assert echo.name and echo.effect
        events.append(E.HOLLOW_ECHO_RESULT)
    assert result.event_kinds == tuple(events)
    assert result.packet["state"] == "overreach"
    assert result.packet["resonance_modifiers"] == {"damage_dice": 2 - ward, "dc": 2 - ward}


CANTRIP = replace(SPELL, spell_tier="cantrip", focus_cost=0)
VEYTHAR = ({"kind": "flickering_damage_dice", "value": 2},)
IMMUNITY = ({"kind": "ward_penalty_immunity", "value": True},)


@pytest.mark.parametrize(
    "spell, total, simplest, ward, rows, dice, dc",
    [
        pytest.param(SPELL, 6, False, False, VEYTHAR, 2, 0, id="flickering-amplified"),
        pytest.param(CANTRIP, 0, True, False, VEYTHAR, 2, 0, id="stable-simplest"),
        pytest.param(CANTRIP, 9, True, False, VEYTHAR, 4, 2, id="overreach-simplest"),
        pytest.param(CANTRIP, 0, False, False, VEYTHAR, 0, 0, id="no-entitlement"),
        pytest.param(SPELL, 0, True, False, VEYTHAR, 0, 0, id="standard-excluded"),
        pytest.param(replace(CANTRIP, source="divine"), 6, True, False, VEYTHAR, 1, 0, id="divine-excluded"),
        pytest.param(SPELL, 9, False, True, IMMUNITY, 2, 2, id="penalty-immunity"),
    ],
)
def test_loaded_patron_effects(
    spell: Spell, total: int, simplest: bool, ward: bool, rows: tuple[dict, ...], dice: int, dc: int
) -> None:
    generation = generated_resonance(replace(spell, resonance_by_source={spell.source: 6}), ward_active=ward)
    plan = cast_cost(
        spell, focus=10, resonance=total - generation, patron_adjusted_generation=generation, in_combat=True
    )
    facts = CastEffectFacts(
        patron_rows=rows,
        ward_active=ward,
        simplest_mysteries=simplest,
        cantrip_dice="3d6" if spell.spell_tier == "cantrip" else None,
    )
    rolls = (12,) if total == 9 else ()
    result = cast_effects(plan, spell, facts, rolls)
    assert result.packet["resonance_modifiers"] == {"damage_dice": dice, "dc": dc}
    if ward:
        assert result.packet["resonance_generated"] == 3
        assert result.packet["hollow_echo"]["band"] == "whisper"
