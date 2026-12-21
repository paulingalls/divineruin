"""Saving-throw resolution. Zero IO, zero async.

Split from check_resolution.py (resolver-concern split): the d20 success rule
lives in check_resolution._roll_d20_check (the shared SSOT); save-specific
proficiency and effect-on-fail handling stay here.
resolve_saving_throw accepts an optional `rng` for deterministic testing.
"""

import random
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from check_resolution import (
    _ATTR_ABBREV,
    _ATTR_FULL,
    D20CheckCore,
    D20Roll,
    _apply_condition_modifiers,
    roll_bonus_dice,
)
from condition_catalog import PROTECTION_FROM_HOLLOW
from condition_restrictions import mark_save_penalty, saving_throw_advantage
from conditions import get_condition_effects, has_condition
from dramatic import DramaticContext, evaluate_dramatic_context
from rules_engine import attribute_modifier, proficiency_bonus

VALID_SAVE_NAMES = frozenset(_ATTR_FULL.values())


if TYPE_CHECKING:
    from combat_state import CombatState


def is_valid_save_key(save: object) -> bool:
    """True if ``save`` is a recognized save key — a full attribute name ("wisdom") OR a 3-letter
    abbreviation ("wis") that _ATTR_FULL expands. Mirrors exactly what resolve_saving_throw accepts
    (callers expand via _ATTR_FULL first), so the load-time content guard and the runtime resolver
    agree — an author's "wis" that the engine would run no longer fails loud at combat start."""
    return isinstance(save, str) and _ATTR_FULL.get(save.lower(), save.lower()) in VALID_SAVE_NAMES


@dataclass(frozen=True)
class SavingThrowResult:
    save_type: str
    roll: int
    modifier: int
    total: int
    dc: int
    success: bool
    margin: int
    effect_applied: str | None
    narrative_hint: str
    # Crit flags sourced from the shared CheckResult/D20CheckCore (nat-20 / nat-1),
    # so every roll-result packet agrees on crits. Defaulted for back-compat with
    # existing direct constructors; resolve_saving_throw always sets them explicitly.
    critical_success: bool = False
    critical_failure: bool = False
    # Intrinsic dramatic-dice verdict (M4.5): nat-20/nat-1 only — a generic save
    # passes no roll_type, so it is dramatic only on a crit. Defaulted + appended
    # so story-004 encounter-context signals stay additive. See dramatic.py.
    dramatic: bool = False
    context: str = ""
    # Beneficial conditions whose +1d4 was rolled into this save and must now be consumed (M4.8
    # story-002): Blessed and Inspired both apply to saves. Additive + defaulted. An auto-failed
    # save never rolls, so it consumes nothing (the die is not wasted). story-003 reads this to
    # remove + persist.
    consumed_conditions: tuple[str, ...] = ()
    # True when the caller's granted advantage survived to the roll: condition disadvantage
    # (Hollowed's WIS) cancels it, and an auto-failed save never rolls.
    advantage_applied: bool = False
    d20: D20Roll | None = None
    success_override: str | None = None
    rally_sources: tuple[str, ...] = ()
    originating_participant_id: str | None = None
    oath_justice: dict | None = None

    combat_id: str | None = None
    round_number: int | None = None
    oath_timed: dict | None = None

    def oath_fields(self) -> dict:
        fields = {}
        if self.combat_id is not None:
            fields.update(combat_id=self.combat_id, round_number=self.round_number)
        if self.oath_justice is not None:
            fields["oath_justice"] = self.oath_justice
        if self.oath_timed is not None:
            fields["oath_timed"] = self.oath_timed
        return fields

    def has_receipt(self) -> bool:
        return bool(self.rally_sources or self.oath_justice is not None or self.oath_timed is not None)

    def receipt_fields(self, roller_id: str, *, prefix: str = "") -> dict:
        from encounter_facts import rally_receipt

        fields = {
            "save_type": self.save_type,
            f"{prefix}roll": self.roll,
            f"{prefix}total": self.total,
            f"{prefix}dc": self.dc,
            f"{prefix}success": self.success,
            **self.oath_fields(),
            **rally_receipt(roller_id, self.rally_sources),
        }
        if self.success_override is not None:
            fields["success_override"] = self.success_override
        return fields


def resolve_saving_throw(
    player_data: dict,
    save_type: str,
    dc: int,
    effect_on_fail: str,
    rng: random.Random | None = None,
    dc_mod: int = 0,
    *,
    bonus_dice_eligible: bool = True,
    advantage: bool = False,
    scholars_ward: bool = False,
    hollow_source: bool = False,
    modifier_bonus: int = 0,
    rally_sources: tuple[str, ...] = (),
    originating_participant_id: str | None = None,
) -> SavingThrowResult:
    # Engine-automatic saves pass False to leave single-use dice for chosen rolls.
    save_lower = save_type.lower()
    if save_lower not in VALID_SAVE_NAMES:
        raise ValueError(f"Unknown save type: '{save_type}'")

    # Encounter-role overlay (M4.7, story-001): a role-boosted SOURCE (e.g. a Boss ability) makes
    # its target's save harder via dc_mod (Boss +2, Elite +1, Minion -1). Defaults to identity. The
    # effective DC is reported on the packet so narration/UI see the real threshold. The live caller
    # is the M13 enemy-condition resolver (combat_enemy_action._resolve_enemy_condition_packet), which
    # threads dc_mod=attacker.dc_mod so an enemy's role scaling reaches the target's save DC.
    dc = dc + dc_mod

    attributes = player_data.get("attributes", {})
    score = attributes.get(save_lower, 10)
    conditions = player_data.get("conditions") or []
    mod = attribute_modifier(score) + modifier_bonus + mark_save_penalty(conditions, originating_participant_id)

    save_proficiencies = player_data.get("saving_throw_proficiencies", [])
    if any(p.lower() == save_lower for p in save_proficiencies):
        level = player_data.get("level", 1)
        mod += proficiency_bonus(level)

    # Condition effects (M4.3): a condition can auto-fail this save (Stunned/Paralyzed
    # auto-fail STR/DEX), flatly modify it (Exhausted -1/stack), or impose disadvantage.
    effects = get_condition_effects(conditions)
    scopes = {_ATTR_ABBREV.get(save_lower, save_lower)}
    flat_mod, condition_advantage, disadvantage, auto_fail = _apply_condition_modifiers(effects, scopes)
    if auto_fail:
        return SavingThrowResult(
            save_type=save_lower,
            roll=0,
            # Report the same modifier the rolled path would (mod + condition flat_mod),
            # so an auto-failed save's packet doesn't understate the penalty when an
            # auto-fail condition (Stunned) co-exists with a flat one (Exhausted).
            modifier=mod + flat_mod,
            total=0,
            dc=dc,
            success=False,
            margin=-dc,
            critical_success=False,
            critical_failure=False,
            effect_applied=effect_on_fail,
            narrative_hint="The condition leaves you unable to resist.",
            originating_participant_id=originating_participant_id,
            dramatic=False,
            context="",
        )

    bonus = roll_bonus_dice(
        effects,
        "save",
        rng=rng,
        spoken_buffs_eligible=player_data.get("spoken_buffs_eligible", True),
        single_use_eligible=bonus_dice_eligible,
    )
    save_modifier = mod + flat_mod + bonus.total + len(rally_sources)
    ward_advantage = scholars_ward and effect_on_fail.strip().lower() == "hollowed"
    condition_advantage = condition_advantage or saving_throw_advantage(conditions)
    protected = hollow_source and has_condition(conditions, PROTECTION_FROM_HOLLOW)
    d20 = D20Roll(save_modifier, dc, advantage or condition_advantage or ward_advantage or protected, disadvantage)
    return _save_result(
        SavingThrowResult(
            save_type=save_lower,
            roll=0,
            modifier=save_modifier,
            total=0,
            dc=dc,
            success=False,
            margin=0,
            effect_applied=effect_on_fail,
            narrative_hint="",
            consumed_conditions=bonus.consumed,
            advantage_applied=advantage and not disadvantage,
            d20=d20,
            rally_sources=rally_sources,
            originating_participant_id=originating_participant_id,
        ),
        d20.roll(rng),
        effect_on_fail,
    )


def _save_result(original: SavingThrowResult, core: D20CheckCore, effect_on_fail: str) -> SavingThrowResult:
    verdict = evaluate_dramatic_context(DramaticContext(raw_die=core.roll))
    return replace(
        original,
        roll=core.roll,
        total=core.total,
        success=core.success,
        margin=core.margin,
        critical_success=core.critical_success,
        critical_failure=core.critical_failure,
        effect_applied=None if core.success else effect_on_fail,
        narrative_hint=core.narrative_hint,
        dramatic=verdict.dramatic,
        context=verdict.context,
    )


def roll_participant_save(
    participant,
    save: str,
    dc: int,
    effect_on_fail: str,
    *,
    dc_mod: int = 0,
    bonus_dice_eligible: bool = False,
    include_proficiency: bool = True,
    rng: random.Random | None = None,
    advantage: bool = False,
    originating_participant_id: str | None = None,
    combat_state: "CombatState | None" = None,
) -> SavingThrowResult:
    """Roll a CombatParticipant's saving throw against ``dc`` (+ ``dc_mod``).

    Builds the resolve_saving_throw ``player_data`` from the participant's attributes/level/
    conditions and expands a 3-letter save abbreviation ("wis") to the full attribute name
    ("wisdom"). Duck-typed on the participant (no session_data import) to keep this module IO/type-free.

    The single SSOT for a CombatParticipant save: the Beat-4 tick-clear (combat_packet) and the
    enemy condition-infliction resolver (combat_enemy_action) both call it so their save math can't
    diverge. ``bonus_dice_eligible`` defaults False (the engine-adjacent callers do not spend the
    target's single-use +1d4). ``include_proficiency`` gates the save-proficiency bonus: the
    enemy-inflicted save (an active save the target makes) honors it (default True), while the
    Beat-4 tick-clear passes False to PRESERVE its pre-M13 clear odds — folding proficiency into the
    tick-clear would be an untested M4.3 balance shift, out of scope for the M13 dedup."""
    # Lowercase BEFORE expansion so this matches is_valid_save_key exactly (which lowercases): an
    # uppercase abbrev like "WIS" (the codebase's house style, e.g. items.json "DC 13 CON") that
    # passes the load gate must also expand here — else it slips through to resolve_saving_throw
    # unexpanded and raises "Unknown save type" mid-fight, the load-gate/runtime divergence this SSOT exists to prevent.
    from ability_combat_registry import save_advantage
    from encounter_effect_registry import save_modifier
    from encounter_facts import pending_rally

    save_type = _ATTR_FULL.get(save.lower(), save.lower())
    item_advantage = save_type in participant.save_advantages
    player_data = {
        "attributes": participant.attributes,
        "level": participant.level,
        "conditions": participant.conditions,
        "saving_throw_proficiencies": participant.saving_throw_proficiencies if include_proficiency else [],
    }
    source = (
        combat_state.get_participant(originating_participant_id)
        if combat_state is not None and originating_participant_id is not None
        else None
    )
    return resolve_saving_throw(
        player_data,
        save_type,
        dc,
        effect_on_fail,
        rng=rng,
        dc_mod=dc_mod,
        bonus_dice_eligible=bonus_dice_eligible,
        advantage=advantage or item_advantage or save_advantage(combat_state, participant.id),
        scholars_ward=participant.scholars_ward,
        hollow_source=source is not None and source.hollow is not None,
        modifier_bonus=save_modifier(combat_state, participant.id),
        rally_sources=pending_rally(combat_state, participant.id),
        originating_participant_id=originating_participant_id,
    )
