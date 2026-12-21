"""Validate which player reactions may answer the current combat window."""

from __future__ import annotations

import math

import abilities
import ability_voice_rules
import combat_counter_reactions
import combat_melee_approach
import combat_voice_rules
import conditions
import reaction_catalog
import reaction_spend
import reaction_windows
import terrain
from ability_voice_rules import DISSONANT_WHISPER, IMPLANT_DOUBT
from combat_ability import _find_action
from combat_spatial import distance, inside, position, require_spatial
from combat_structures import blocked_reason, line_blocker
from communication_voice_rules import DeliveryRefused
from condition_catalog import SHIELD_OF_FAITH
from condition_restrictions import cannot_act, no_reactions
from encounter_actions import action_kinds
from encounter_registry import is_hollow_reaction_subject
from session_data import CombatState

# Ally windows name somebody other than the reactor by definition; enemy event windows describe
# the acting enemy rather than the player affected by the reaction.
SELF_TARGETED_REACTION_WINDOWS = frozenset({"on_hit", "on_targeted", "on_condition_imposed"})
UNBOUND_REACTION_WINDOWS = frozenset(
    {"on_ally_hit", "on_ally_targeted", "on_enemy_miss", "on_enemy_move", "on_spell_cast", "on_enemy_action"}
)
HOLLOW_CATEGORIES = frozenset({"hollow_drift", "hollow_rend", "hollow_wrack"})
_SOCIAL_SUBJECTS = {
    "marshal_countermand": "command",
    "spy_plausible_deniability": "accusation",
}


class ReactionUnavailable(ValueError):
    """A known reaction is unavailable in valid combat state."""


def is_hollow(actor) -> bool:
    return (
        is_hollow_reaction_subject(actor) or actor.category in HOLLOW_CATEGORIES or actor.type == "temporary_hollowed"
    )


def _validate_social_subject(state: CombatState, actor_id: str, ability_id: str, window: dict) -> None:
    actual = window["action_kind"]
    required = _SOCIAL_SUBJECTS.get(ability_id)
    if required is not None and actual != required:
        raise ReactionUnavailable(
            f"reaction {ability_id!r} requires subject {required!r}, but held subject is {actual!r}"
        )
    if ability_id == "spy_plausible_deniability" and window["target_id"] != actor_id:
        raise ReactionUnavailable(
            f"reaction {ability_id!r} belongs to accused reactor {actor_id!r}, "
            f"but the accusation targets {window['target_id']!r}"
        )
    if ability_id == "diplomat_objection":
        if window["stage"] != reaction_windows.PRE_ROLL:
            raise ReactionUnavailable(
                f"reaction {ability_id!r} requires stage {reaction_windows.PRE_ROLL!r}, "
                f"but the open stage is {window['stage']!r}"
            )
        acting_enemy = state.get_participant(window["actor_id"])
        if acting_enemy is None:
            raise ValueError(f"reaction window names missing actor {window['actor_id']!r}")
        if is_hollow(acting_enemy):
            raise ReactionUnavailable(f"reaction {ability_id!r} has no effect on Hollow actor {acting_enemy.id!r}")


def validate_reaction_activation(state: CombatState, actor_id: str, ability_id: str) -> None:
    """Raise unless ``actor_id`` may spend a reaction on ``ability_id`` right now.

    The permission is an OPEN WINDOW (story-017, decision 46), not a pre-declaration: the player
    shouts "I block!" in conversational time, against a held enemy blow the DM has just narrated.
    Beat 1 could not know whether that blow would hit, miss, or land at all, so the declared
    trigger was an unmakeable judgement; the window the Beat-3 pump is paused on knows.

    The open-window check is deliberately not a beat comparison. A beat gate has to track the
    pause it guards and cannot fail loud when it drifts: the RESOLUTION gate this replaced was
    left behind by story-016's move of the pause to NARRATION, and silently refused every held
    window it existed to protect.

    Validation ONLY -- it deliberately does not return a new state. An earlier shape deep-copied
    ``state`` here and the caller assigned the copy back after its await, which erased anything
    another in-place writer committed meanwhile (draethar_inner_fire mutates participants
    directly; it holds combat_state_lock now, but a snapshot still cannot see a write taken after
    it). The caller records the spend as one field write instead."""
    _validate_for_window(state, actor_id, reaction_catalog.get_reaction(ability_id), state.open_window)


def _validate_for_window(
    state: CombatState, actor_id: str, reaction: reaction_catalog.Reaction, window: dict | None
) -> None:
    ability_id = reaction.id
    if window is not None:
        if not isinstance(window, dict) or window.get("stage") not in reaction_windows.STAGES:
            raise ValueError("Malformed reaction window")
        for key in ("id", "actor_id", "action_kind"):
            if not isinstance(window[key], str) or not window[key]:
                raise ValueError(f"Malformed reaction window {key}")
        if not isinstance(window.get("triggers"), list) or not window["triggers"]:
            raise ValueError("Malformed reaction window triggers")
        if any(trigger not in abilities.REACTION_WINDOWS for trigger in window["triggers"]):
            raise ValueError("Malformed reaction window trigger")
        if window["action_kind"] not in action_kinds():
            raise ValueError("Malformed reaction window action_kind")
        if state.get_participant(window["actor_id"]) is None:
            raise ValueError("Reaction window actor is not a participant")
        target_id = window["target_id"]
        targeted = set(window["triggers"]) & (SELF_TARGETED_REACTION_WINDOWS | {"on_ally_hit", "on_ally_targeted"})
        if (targeted or target_id is not None) and (
            not isinstance(target_id, str) or not target_id or state.get_participant(target_id) is None
        ):
            raise ValueError("Reaction window target is not a participant")
    actor = state.get_participant(actor_id)
    if actor is None or actor.type != "player":
        raise ReactionUnavailable("only players can activate reactions")
    if actor.is_fallen:
        raise ReactionUnavailable(f"player {actor_id!r} is down and cannot react")
    if no_reactions(actor.conditions):
        raise ReactionUnavailable(f"{actor.name} ({actor.id}) cannot take reactions")
    if blocked := cannot_act(actor.conditions):
        raise ReactionUnavailable(f"{actor.name} ({actor.id}) is {blocked[0]} and cannot react")

    # Before the window check: combat_hold never opens a window a non-owner can answer, so "no
    # window is open" would send the DM waiting for one that cannot come.
    if actor.has_reaction_ability is not True:
        raise ReactionUnavailable(f"player {actor_id!r} owns no reaction ability, so {ability_id!r} cannot be spent")
    # Narrower than has_reaction_ability on purpose: reaction_ids is what offered_reactions
    # surfaces, so the gate refuses exactly the ids the DM was never handed.
    if ability_id not in actor.reaction_ids:
        raise ReactionUnavailable(f"player {actor_id!r} does not own reaction {ability_id!r}")

    if ability_id == IMPLANT_DOUBT and state.held_actions:
        from combat_hold_actions import _attack_action

        if _attack_action(state, state.held_actions[0]) is None:
            raise ReactionUnavailable("Implant Doubt only answers enemy attack rolls.")

    if window is None:
        raise ReactionUnavailable("no reaction window is open; a reaction interrupts a held enemy action")

    catalog_window = reaction.window
    if catalog_window not in window["triggers"]:
        raise ReactionUnavailable(
            f"reaction {ability_id!r} fires on {catalog_window!r}, but the open window "
            f"{window['id']!r} offers {window['triggers']}"
        )

    if catalog_window == reaction_windows.SPELL_CAST:
        spatial = require_spatial(state)
        if not inside(position(spatial, actor_id), position(spatial, window["actor_id"]), 60):
            raise ReactionUnavailable("Counterspell requires being within 60 ft of the caster")

    if ability_id == reaction_spend.INTERCEPT:
        target = state.get_participant(window["target_id"])
        assert target is not None
        if not target.is_ally:
            raise ReactionUnavailable("Intercept protects allies")
        if target.id == actor_id:
            raise ReactionUnavailable("Intercept protects another ally")
        spatial = require_spatial(state)
        if not inside(position(spatial, actor_id), position(spatial, target.id), 5):
            raise ReactionUnavailable("Intercept requires being within 5 ft of the struck ally")
        if any(
            reaction_spend.intercepts_damage(entry) and entry["window_id"] == window["id"]
            for entry in state.reactions_available.values()
        ):
            raise ReactionUnavailable("This hit was already intercepted")

    if ability_id == reaction_catalog.SHIELD_OF_FAITH:
        target = state.get_participant(window["target_id"])
        assert target is not None
        if not target.is_ally:
            raise ReactionUnavailable("Shield of Faith protects allies")
        if target.id == actor_id:
            raise ReactionUnavailable("Shield of Faith protects another ally")
        spatial = require_spatial(state)
        if not inside(position(spatial, actor_id), position(spatial, target.id), 30):
            raise ReactionUnavailable("Shield of Faith requires being within 30 ft of the struck ally")
        pending_wards = {
            entry["window_id"] for entry in state.reactions_available.values() if entry["ability_id"] == ability_id
        }
        if conditions.has_condition(target.conditions, SHIELD_OF_FAITH) or window["id"] in pending_wards:
            raise ReactionUnavailable(f"{target.name} is already warded by Shield of Faith.")

    if catalog_window == reaction_windows.ENEMY_MOVE:
        if window["stage"] != reaction_windows.MOVEMENT:
            raise ReactionUnavailable("Enemy movement reactions require a movement window")
        mover = state.get_participant(window["actor_id"])
        assert mover is not None
        if mover.is_fallen or mover.is_ally:
            raise ReactionUnavailable("Enemy movement reactions require a standing hostile")
        if ability_id == reaction_catalog.NATURES_GRASP:
            if window.get("before_movement") is not True:
                raise ReactionUnavailable("Nature's Grasp requires the start of a move")
            if state.terrain is None:
                raise ValueError("Nature's Grasp requires cached combat terrain")
            if not terrain.is_natural(state.terrain):
                raise ReactionUnavailable("Nature's Grasp requires natural terrain")
            if distance(position(state.spatial, actor_id), window["endpoint"]) > 30:
                raise ReactionUnavailable("Nature's Grasp requires an endpoint within 30 ft")
        if ability_id == reaction_catalog.OPPORTUNITY_STRIKE:
            if actor_id not in window["reactors"]:
                raise ReactionUnavailable(f"{actor_id!r} has no Opportunity Strike at this exit")
            weapon = window["reactors"][actor_id]
            if not combat_melee_approach.is_melee(weapon["action"]):
                raise ReactionUnavailable("Opportunity Strike requires a melee weapon")
            reach = weapon["reach"]
            separation = distance(position(state.spatial, actor_id), position(state.spatial, mover.id))
            if separation > reach and not math.isclose(separation, reach, rel_tol=1e-12):
                raise ReactionUnavailable("Opportunity Strike target is beyond melee reach")
            if blocker := line_blocker(state, actor_id, mover.id, melee=True):
                raise ReactionUnavailable(blocked_reason(blocker))

    if ability_id == DISSONANT_WHISPER:
        from combat_hold_actions import _attack_action

        if _attack_action(state, state.held_actions[0]) is None:
            raise ReactionUnavailable("Dissonant Whisper only answers enemy attack rolls.")
    if ability_id == IMPLANT_DOUBT:
        if window["stage"] != reaction_windows.POST_ROLL:
            raise ReactionUnavailable("Implant Doubt requires the post-roll window of an attack.")
        head = state.held_actions[0]
        if head["roll"] is not None:
            if not head["roll"]["attack_result"]["hit"]:
                raise ReactionUnavailable("Implant Doubt requires a successful attack roll.")
            if "attack_context" not in head:
                raise ReactionUnavailable("Implant Doubt needs an attack with saved reroll context.")

    _validate_social_subject(state, actor_id, ability_id, window)

    if catalog_window in SELF_TARGETED_REACTION_WINDOWS:
        if window["target_id"] != actor_id:
            raise ReactionUnavailable(
                f"reaction {ability_id!r} requires a window targeting reactor {actor_id!r}, "
                f"but the open window targets {window['target_id']!r}"
            )
    elif catalog_window not in UNBOUND_REACTION_WINDOWS:
        raise ValueError(f"unclassified reaction window {catalog_window!r} has no target-binding policy")

    if ability_id in (*reaction_spend.COUNTERS, reaction_spend.SIDESTEP):
        attacker = state.get_participant(window["actor_id"])
        assert attacker is not None
        head = state.held_actions[0]
        action = _find_action(attacker, head["declaration"]["action"])
        if action is None or not combat_melee_approach.is_melee(action):
            raise ReactionUnavailable(f"{ability_id} requires an incoming melee attack.")
        if ability_id == reaction_spend.RIPOSTE:
            weapon = next(iter(actor.action_pool), None)
            try:
                combat_counter_reactions.validate_weapon(state, actor_id, attacker.id, weapon)
            except ValueError as error:
                raise ReactionUnavailable(str(error)) from error

    if reaction.spell is not None:
        combat_voice_rules.guard_spell(state, actor_id, reaction.spell)
    else:
        recipient_ids = []
        if ability_voice_rules.policy(ability_id) in (
            ability_voice_rules.DeliveryPolicy.BOTH,
            ability_voice_rules.DeliveryPolicy.HEARING,
        ):
            recipient_ids = [ability_voice_rules.reaction_recipient(ability_id, window)]
        ability_voice_rules.require_ability_delivery(ability_id, state, actor_id, recipient_ids)

    if reaction_spend.is_spent(state.reactions_available.get(actor_id)):
        raise ReactionUnavailable(f"player {actor_id!r} already spent their reaction this round")


def offered_reactions(state: CombatState) -> list[dict]:
    """The reaction ids the DM may pass to activate at the open window (constraint 6).

    Built from the activation validator itself, so the ids the DM is handed, and combat_hold's
    decision to pause at all, match exactly what activate will accept."""
    return offers_for_window(state, state.open_window)


def offers_for_window(state: CombatState, window: dict | None) -> list[dict]:
    """Offer reactions for a candidate window without opening it."""
    offered = []
    for participant in state.participants:
        for ability_id in participant.reaction_ids:
            # Outside the try: a stored id the catalog no longer knows is a defect, not an ineligible reaction.
            reaction = reaction_catalog.get_reaction(ability_id)
            try:
                _validate_for_window(state, participant.id, reaction, window)
            except (ReactionUnavailable, DeliveryRefused):
                continue
            entry = {"actor_id": participant.id, "id": ability_id, "name": reaction.name}
            if ability_id == reaction_spend.SIDESTEP:
                entry["destination"] = combat_counter_reactions.SIDESTEP_CUE
            offered.append(entry)
    return offered
