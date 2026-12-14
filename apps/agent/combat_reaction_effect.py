"""What a spent reaction does to the held blow it answered."""

from __future__ import annotations

import logging
from typing import cast

import ability_voice_rules
import check_resolution
import combat_grapple
import combat_reaction_contest
import combat_structures
import conditions
import encounter_effect_registry
import reaction_catalog
import reaction_spend
import reaction_windows
from ability_voice_rules import IMPLANT_DOUBT
from combat_ability import _find_action
from combat_attack_roll import held_reaction_ac
from combat_participant import SHIELD_SPELL_AC_BONUS
from combat_reaction_defense import BRACE, SHIELD_SPELLS, THOUGHT_SHIELD, apply_bark_skin, brace, halve, recheck_ac
from condition_catalog import CONDITION_CATALOG, SHIELD_OF_FAITH
from declarations import resolve_declaration
from session_data import CombatParticipant, CombatState

logger = logging.getLogger("divineruin.tools")

HALVES_DAMAGE = frozenset({"rogue_uncanny_dodge"})
BARK_SKIN = frozenset({"druid_bark_skin", "warden_bark_skin", "primal_bark_skin"})
SHIELD_BEARING = frozenset({"guardian_retaliating_shield"})
SLIPPERY_REACTIONS = frozenset({"rogue_slippery", "spy_slippery"})
AC_BONUS = {
    "cleric_shield_of_faith": 2,
    "oracle_shield_of_faith": 2,
    "paladin_shield_of_faith": 2,
    "marshal_interceding_order": 2,
}
SAVE_ADVANTAGE = {
    "bard_countercharm": frozenset({"frightened", "charmed"}),
    "diplomat_countercharm": frozenset({"frightened", "charmed"}),
}


def bound_spends(state, head: dict, stage: str, *, window_id: str | None = None) -> list[dict]:
    """Every spend answering this held action at this stage, with each reactor's id.

    ``held_seq`` is what makes a reaction change only the blow it was spent against; ``stage``
    is what stops a pre-roll spend from firing when the post-roll window closes. Movement can
    open several windows per action, so it also matches the opaque id of the closing window.

    A legacy bool upgraded by ``reaction_spend.normalize`` carries ``stage: None`` and so matches
    nothing — "spent, no binding" applies no modifier, exactly as that upgrade documents.
    """
    return [
        {"actor_id": actor_id, **entry}
        for actor_id, entry in state.reactions_available.items()
        if reaction_spend.is_spent(entry)
        and entry["stage"] == stage
        and entry["held_seq"] == head["seq"]
        and (stage != reaction_windows.MOVEMENT or entry["window_id"] == window_id)
    ]


def intercept_target(state, head: dict) -> CombatParticipant | None:
    spends = [
        spend
        for spend in bound_spends(state, head, reaction_windows.POST_ROLL)
        if reaction_spend.intercepts_damage(spend)
    ]
    if not spends:
        return None
    (spend,) = spends
    target = state.get_participant(spend["actor_id"])
    if target is None:
        raise ValueError(f"Intercept names missing guardian {spend['actor_id']!r}")
    return target


def ac_bonus(state, head: dict) -> int:
    """Use live recipient eligibility until the roll freezes its contribution."""
    if head.get("roll") is not None:
        return held_reaction_ac(head)

    return max(
        (
            AC_BONUS.get(spend["ability_id"], 0)
            for spend in bound_spends(state, head, reaction_windows.PRE_ROLL)
            if ability_voice_rules.reaction_effect_eligible(state, head, spend)
        ),
        default=0,
    )


def save_advantage(state, head: dict, condition: str | None) -> bool:
    return any(
        condition in SAVE_ADVANTAGE.get(spend["ability_id"], ())
        and ability_voice_rules.reaction_effect_eligible(state, head, spend)
        for spend in bound_spends(state, head, reaction_windows.PRE_ROLL)
    )


def shield_reaction(state, head: dict) -> str | None:
    """The post-roll spend that puts a shield in the blow's way, if the reactor is the one hit.

    A shield hit is accrued off the TARGET's inventory (combat_support reads
    ``get_player_inventory(target.id)`` and selects equipped shield gear from its item and
    material rows), so a reactor who is not the target has no gear in that call — reporting
    one would wear the wrong player's shield.
    """
    target = _held_target(state, head)
    if target is None:
        return None
    return next(
        (
            spend["ability_id"]
            for spend in bound_spends(state, head, reaction_windows.POST_ROLL)
            if spend["ability_id"] in SHIELD_BEARING and spend["actor_id"] == target.id
        ),
        None,
    )


def grapple_blocked(state, head: dict) -> bool:
    target = _held_target(state, head)
    return target is not None and any(
        spend["ability_id"] in SLIPPERY_REACTIONS and spend["actor_id"] == target.id
        for spend in bound_spends(state, head, reaction_windows.POST_ROLL)
    )


def record_shield_wear(packets: list[dict], state, head: dict, summary: dict) -> None:
    """Name the shield's wear on the reaction packet, once the resolved blow reports it happened.

    Not decided at window close: the accrual needs the player's INVENTORY, which only
    ``apply_attack_result`` reads (an async query), so "a shield reaction was spent" is not yet "a
    shield took the hit" — a guardian with nothing equipped accrues nothing. Reading it back off
    the resolved summary keeps ``mechanical_effect`` a statement of what happened rather than of
    what was attempted.
    """
    target = _held_target(state, head)
    if target is None or "shield" not in (summary.get("durability") or {}):
        return
    packet = next(
        (
            row
            for row in packets
            if row["actor_id"] == target.id and row["ability_id"] in SHIELD_BEARING and row["mechanical_effect"] is None
        ),
        None,
    )
    if packet is not None:
        packet["mechanical_effect"] = "shield_durability"


def record_intercept(packets: list[dict], summary: dict) -> None:
    if not summary.get("hit"):
        return
    recipient = summary.get("damage_target_id")
    for packet in packets:
        if packet["actor_id"] == recipient and packet["ability_id"] == reaction_spend.INTERCEPT:
            packet["mechanical_effect"] = "damage_intercepted"


def record_save_advantage(packets: list[dict], summary: dict) -> None:
    """Label the reaction from the resolved save: ``close`` runs before the save is rolled."""
    if not summary.get("save_advantage"):
        return
    packet = next(
        (row for row in packets if row["ability_id"] in SAVE_ADVANTAGE and row["mechanical_effect"] is None),
        None,
    )
    if packet is not None:
        packet["mechanical_effect"] = "save_advantage"


def _held_target(state, head: dict):
    declaration = resolve_declaration(head["declaration"])
    return state.get_participant(declaration.target_id) if declaration.target_id else None


def _apply(
    state,
    head: dict,
    window: dict,
    spend: dict,
    attack_action: dict | None,
    contest: dict | None,
    ac_spend: dict | None = None,
    hesitated: bool = False,
    defer_damage_reductions: bool = False,
) -> dict | None:
    ability_id = spend["ability_id"]
    target = _held_target(state, head)

    if contest is not None:
        if not contest["success"]:
            return None
        return {"mechanical_effect": combat_reaction_contest.EFFECTS[ability_id]}

    if window["stage"] == reaction_windows.PRE_ROLL and ability_id in SHIELD_SPELLS:
        if attack_action is None:
            return {"reason": "Shield Spell only protects against attack rolls."}
        state.get_participant(spend["actor_id"]).shield_spell_active = True
        return {
            "mechanical_effect": "target_ac_bonus",
            "ac_bonus": SHIELD_SPELL_AC_BONUS,
            "shield_spell_applied": True,
        }

    if hesitated:
        return None
    if window["stage"] == reaction_windows.PRE_ROLL:
        if spend is ac_spend and attack_action is not None:
            return {"mechanical_effect": "target_ac_bonus"}
        return None

    if ability_id in BARK_SKIN and target is not None and spend["actor_id"] == target.id:
        apply_bark_skin(head, target)
        return {"mechanical_effect": "round_ac_bonus"}

    if ability_id == reaction_catalog.SHIELD_OF_FAITH:
        assert target is not None
        target.conditions = conditions.apply_condition(
            target.conditions, SHIELD_OF_FAITH, originating_participant_id=spend["actor_id"]
        )
        bonus = CONDITION_CATALOG[SHIELD_OF_FAITH].ac_modifier
        recheck_ac(head, target, bonus)
        head["shield_of_faith_ac"] = bonus
        return {"mechanical_effect": "target_ac_bonus", "target_id": target.id, "ac_bonus": bonus}

    if ability_id in HALVES_DAMAGE or ability_id == BRACE:
        if defer_damage_reductions:
            return None
        return _reduce_damage(state, head, spend)

    if ability_id in SLIPPERY_REACTIONS and target is not None and spend["actor_id"] == target.id:
        if "completed_condition" in head:
            chamber_id = head["completed_condition"]["chamber_id"]
            chamber = state.get_participant(chamber_id)
            containment = encounter_effect_registry.containment_escape(state, target.id)
            if chamber is None or containment is None or containment[0] != chamber_id:
                raise ValueError(f"Entomb chamber {chamber_id!r} is not linked to {target.id!r}")
            combat_structures.collapse_wall(state, chamber)
            return {"mechanical_effect": "restraint_escaped"}
        if conditions.has_condition(target.conditions, "grappled"):
            return {"mechanical_effect": "grapple_blocked_still_held"}
        return {"mechanical_effect": "grapple_escaped"}
    return None


def _reduce_damage(state, head: dict, spend: dict) -> dict | None:
    target = _held_target(state, head)
    if spend["ability_id"] == BRACE:
        reduction, prevented = brace(head, state.get_participant(spend["actor_id"]))
        return {"mechanical_effect": "damage_reduced", "damage_reduction": reduction, "damage_prevented": prevented}
    if head["roll"] is not None and target is not None and spend["actor_id"] == target.id:
        halve(head, target)
        logger.info("reaction %s halved %s's blow against %s", spend["ability_id"], head["actor_id"], target.id)
        return {"mechanical_effect": "damage_halved"}
    return None


def settle_disruption_defenses(state, head: dict) -> None:
    for packet in head["pending_reaction_packets"]:
        if packet["ability_id"] in HALVES_DAMAGE or packet["ability_id"] == BRACE:
            if head["roll"]["attack_result"]["hit"]:
                packet.update(_reduce_damage(state, head, packet) or {})
            else:
                packet["reason"] = "The attack misses, so there is no damage to reduce."


def _counterspell(state: CombatState, head: dict, spend: dict, rng) -> dict:
    caster = state.get_participant(head["actor_id"])
    reactor = state.get_participant(spend["actor_id"])
    assert caster is not None and reactor is not None
    action = _find_action(caster, resolve_declaration(head["declaration"]).action)
    assert action is not None
    check = check_resolution.resolve_check(
        reactor.attributes["intelligence"], reactor.level, "untrained", 10 + action["spell_focus_cost"], rng=rng
    )
    return {
        "counterspell_check": {
            "roll": check.roll,
            "modifier": check.modifier,
            "total": check.total,
            "dc": check.dc,
            "success": check.success,
        },
        **({"mechanical_effect": "spell_negated", "countered_spell": action["name"]} if check.success else {}),
    }


def close(state, head: dict, window: dict, *, attack_action: dict | None, contest_rng=None) -> list[dict]:
    """Apply what every reaction spent at ``window`` does to ``head``: one packet per spend.

    Shield Spell wards later attacks even when Objection stops the triggering attack.

    Called by ``combat_hold.pump`` before it applies a held attack or emits a completed condition packet.

    The packet is SYNTHESIZED here rather than read from a declaration: story-017 retired
    ``DeclarationType.REACTION``, so a reaction produces no declaration packet at all. ``resolved``
    is kept for shape parity with every other packet and carries no claim — ``mechanical_effect``
    is the load-bearing field, which is note 0f3945fa(f) answered ("resolved: true meant only that
    the resource was spent").

    ``attack_action`` is the pump's own verdict on whether this held action swings an attack roll,
    passed in rather than re-derived: the predicate belongs to combat_hold, which imports this
    module.
    """
    spends = bound_spends(state, head, window["stage"])
    contests = [combat_reaction_contest.resolve_or_reuse(state, head, spend, rng=contest_rng) for spend in spends]
    hesitated = combat_reaction_contest.hesitated(head)
    ac_candidates = [spend for spend in spends if ability_voice_rules.reaction_effect_eligible(state, head, spend)]
    ac_spend = max(ac_candidates, key=lambda spend: AC_BONUS.get(spend["ability_id"], 0), default=None)
    if ac_spend is not None and ac_spend["ability_id"] not in AC_BONUS:
        ac_spend = None
    # The provisional hit opens the window. Reductions apply to whichever attack survives it.
    defer_damage_reductions = (
        "attack_context" in head
        and window["stage"] == reaction_windows.POST_ROLL
        and any(spend["ability_id"] == IMPLANT_DOUBT for spend in spends)
    )
    packets = []
    for spend, contest in zip(spends, contests, strict=True):
        if spend["ability_id"] in reaction_catalog.COUNTERSPELLS:
            effects = _counterspell(state, head, spend, contest_rng)
        else:
            effects = _apply(
                state, head, window, spend, attack_action, contest, ac_spend, hesitated, defer_damage_reductions
            )
        reaction = reaction_catalog.get_reaction(spend["ability_id"])
        packet = {
            "actor_id": spend["actor_id"],
            "resolved": True,
            "declaration_type": "reaction",
            "ability_id": reaction.id,
            "ability_name": reaction.name,
            "narration_cue": reaction.narration_cue,
            "window_id": spend["window_id"],
            "stage": window["stage"],
            "against_actor_id": head["actor_id"],
            "mechanical_effect": None,
            **(effects or {}),
        }
        if contest is not None:
            packet["reactor_total"] = contest["reactor_total"]
            packet["opposer_total"] = contest["opposer_total"]
        effect = packet["mechanical_effect"]
        if effect == "restraint_escaped":
            packet["chamber_id"] = head["completed_condition"]["chamber_id"]
        if effect == "grapple_blocked_still_held":
            target = cast(CombatParticipant, _held_target(state, head))
            grappler_id = combat_grapple.grappler_id(target.conditions)
            if grappler_id is None:
                # validate_condition_dict PERMITS a grappled row with no source ("absent fields are
                # fine"), so this is a shape the read boundary accepts, not corruption — and raising
                # here would escape pump() past its HeldActionUnresolvable catch (a ValueError
                # SUBCLASS), roll the phase back, and re-raise on the persisted row every retry:
                # a wedged combat where the label alone was wrong. The label already tells the truth
                # (still held); only the holder's name is missing, so the DM says "something still
                # has you". HeldActionUnresolvable is not importable here - combat_hold imports this
                # module.
                logger.error("reaction %s: %s is grappled with no source; holder unnamed", reaction.id, target.id)
            else:
                packet["grappler_id"] = grappler_id
        packets.append(packet)
    return packets


def psychic_shield_id(state, head: dict) -> str | None:
    return next(
        (
            spend["actor_id"]
            for spend in bound_spends(state, head, reaction_windows.PRE_ROLL)
            if spend["ability_id"] == THOUGHT_SHIELD
        ),
        None,
    )


def defer_thought_shield(head: dict, packets: list[dict]) -> list[dict]:
    for packet in packets:
        if packet["ability_id"] == THOUGHT_SHIELD:
            head["thought_shield_packet"] = packet
            return [row for row in packets if row is not packet]
    return packets


def finish_thought_shield(head: dict, summary: dict) -> list[dict]:
    packet = head.pop("thought_shield_packet", None)
    if packet is None:
        return []
    # The key marks damage that reached the spender; halving prevents at least 1 of any psychic
    # damage, so a 0 means the damage that landed had none, and no key means none reached them.
    prevented = [
        row["thought_shield_prevented"]
        for row in summary.get("targets", [summary])
        if "thought_shield_prevented" in row
    ]
    if sum(prevented):
        packet.update(mechanical_effect="damage_halved", damage_prevented=sum(prevented))
    elif prevented:
        packet["reason"] = "Thought Shield only reduces psychic damage dealt to the character who spends it."
    else:
        packet["reason"] = "The action dealt no damage to the character who spent it, so there was nothing to reduce."
    return [packet]


def record_settled(packets: list[dict], state, head: dict, summary: dict) -> None:
    record_intercept(packets, summary)
    record_shield_wear(packets, state, head, summary)
    record_save_advantage(packets, summary)
