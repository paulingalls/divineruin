"""The executable action surface shared by declaration validation and the roster."""

from action_contracts_still import STILL_ZONE_KINDS
from combat_recharge import available, initialize
from condition_restrictions import cannot_act, no_reactions
from encounter_action_registry import suppressed
from encounter_actions import action_kind


def available_actions(actor):
    initialize(actor)
    return [
        action
        for action in actor.action_pool
        if available(actor, action)
        and not suppressed(actor)
        and not (actor.creature_id == "hollow_choir" and actor.choir_silence_exposed)
    ]


def item_rider_facts(action):
    return (
        {
            "durability_rider": action["durability_rider"],
            "held_item_id": "Choose from target eligible_held_item_ids; empty if none or companion",
        }
        if "durability_rider" in action
        else {}
    )


def action_summary(actor):
    actions = available_actions(actor)
    summary = {
        "actions": [a["name"] for a in actions],
        "mark_actions": [
            {"name": a["name"], "kind": action_kind(a)} for a in actions if action_kind(a) in ("command", "accusation")
        ],
        "executable_actions": [
            {
                "name": a["name"],
                "kind": action_kind(a),
                "declaration_type": "ability"
                if action_kind(a)
                in ("healing", "prepare_attack", "summon_constructs", "charm", "silence", *STILL_ZONE_KINDS)
                else "attack",
            }
            | {
                "available": a in actions,
                "id": a["name"],
                "reason": "suppressed"
                if suppressed(actor)
                else "silenced"
                if actor.creature_id == "hollow_choir" and actor.choir_silence_exposed
                else "spent"
                if a not in actions
                else None,
            }
            | ({"shape": a["shape"], "reach": a["reach"], "aim": "declared participant"} if "shape" in a else {})
            | item_rider_facts(a)
            for a in actor.action_pool
            if not actor.still_dormant and action_kind(a) != "illusion"
        ],
        "automatic_reactions": []
        if actor.choir_reaction is None
        else [
            {
                "id": actor.choir_reaction["name"],
                "kind": "spell_redirect",
                "available": not actor.is_fallen
                and not actor.is_dead
                and not cannot_act(actor.conditions)
                and not no_reactions(actor.conditions)
                and not suppressed(actor)
                and not actor.choir_silence_exposed,
            }
        ],
    }

    sequence = actor.multiattack_sequence
    if sequence is not None:
        from combat_ability import _find_action

        strikes = [_find_action(actor, ref) for ref in sequence["attacks"]]
        if any(strike is None for strike in strikes):
            raise ValueError(f"{actor.id}: multiattack references an unknown catalog action")
        ready = (
            all(strike in actions for strike in strikes) and not actor.is_fallen and not cannot_act(actor.conditions)
        )
        summary["executable_actions"].append(
            {
                "id": sequence["name"],
                "name": sequence["name"],
                "kind": "multiattack",
                "declaration_type": "multiattack",
                "available": ready,
                "reason": None if ready else "unavailable",
                "strikes": [
                    {"action": strike["name"], **item_rider_facts(strike)} for strike in strikes if strike is not None
                ],
            }
        )
        if ready:
            summary["actions"].append(sequence["name"])
    return summary


def require_available(actor, action):
    if (
        actor.still_dormant
        or suppressed(actor)
        or (actor.creature_id == "hollow_choir" and actor.choir_silence_exposed)
        or not available(actor, action)
    ):
        raise ValueError(
            f"{actor.id}: action {action['name']!r} unavailable; available actions: {action_summary(actor)['actions']}"
        )


def replay_valid(state, head, actor, action, declaration):
    return (
        bool(state.held_actions)
        and head is state.held_actions[0]
        and head.get("execution_receipt")
        == {
            "id": head.get("execution_id"),
            "actor_id": actor.id,
            "action": action["name"].casefold(),
            "target_id": declaration.target_id,
            "round": state.round_number,
        }
        and head.get("execution_id") is not None
        and actor.last_action_execution == head["execution_receipt"]
    )


def begin_execution(state, actor, action, declaration, head=None):
    from uuid import uuid4

    from combat_recharge import spend

    spend(actor, action, state.round_number)
    executed = dict(action)
    attack_roll = (
        action_kind(action) == "attack"
        and not action.get("auto_hit")
        and action.get("resolution") != "save"
        and not action.get("half_on_success")
        and (not action.get("applies_condition") or action.get("damage") not in (None, "", "0", 0))
    )
    if attack_roll and actor.pending_preparation is not None:
        executed["prepared_on_hit"] = actor.pending_preparation["on_hit"]
        if "damage" not in executed["prepared_on_hit"]:
            executed["advantage"] = True
            actor.pending_preparation = None
    if head is not None and "execution_id" not in head:
        head["execution_id"] = uuid4().hex
    receipt = {
        "id": head["execution_id"] if head is not None else uuid4().hex,
        "actor_id": actor.id,
        "action": action["name"].casefold(),
        "target_id": declaration.target_id,
        "round": state.round_number,
    }
    actor.last_action_execution = receipt
    if head is not None:
        head["execution_receipt"] = receipt
        head["executed_action"] = executed
    return executed
