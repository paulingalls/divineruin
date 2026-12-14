"""The Choir's searchable sound and single damage owner."""

from __future__ import annotations

from dataclasses import replace
from functools import partial
from typing import TYPE_CHECKING

import check_resolution
import check_skill
import condition_voice_rules
import db_queries
import event_types as E
from combat_damage_affinity import DAMAGE_TYPES
from combat_events import emit_or_publish
from combat_fate_rolls import packet_save
from declarations import DeclarationType
from dice_roll_payloads import build_saving_throw_dice_roll_payload
from encounter_registry import family_record, is_family_owner
from patron_synergy_combat import spell_damage_type_override

if TYPE_CHECKING:
    from combat_participant import CombatParticipant
    from combat_state import CombatState

KEY = "choir"
SEARCH_TARGET = "choir_sound"
SEARCH_ACTIONS = {"choir_search_perception": "perception", "choir_search_arcana": "arcana"}


def read_record(state: CombatState | None) -> dict | None:
    return family_record(state, KEY)


def owner(state):
    return next((p for p in state.participants if is_family_owner(KEY, p.creature_id)), None)


def initialize(state):
    source = owner(state)
    if source is not None:
        state.family_records[KEY] = {"owner_id": source.id, "phase": "search", "aura_receipts": {}, "silences": {}}


def validate(state):
    source = owner(state)
    record = read_record(state)
    if source is not None and record is None and state.encounter_id == "":
        return
    if source is None:
        if record is not None:
            raise ValueError("Choir state without source")
        return
    if not isinstance(record, dict) or record.get("owner_id") != source.id:
        raise ValueError("Choir source identity missing")
    if set(record) != {"owner_id", "phase", "aura_receipts", "silences"}:
        raise ValueError("invalid Choir state fields")
    if record["phase"] not in {"search", "exposed", "destroyed"}:
        raise ValueError("invalid Choir phase")
    if (record["phase"] == "destroyed") != (source.hp_current == 0 and source.hollow_death_resolved):
        raise ValueError("Choir phase disagrees with owner destruction")
    if not isinstance(record["aura_receipts"], dict) or any(
        actor not in state.initiative_order or type(turn) is not int or not 1 <= turn <= state.round_number
        for actor, turn in record["aura_receipts"].items()
    ):
        raise ValueError("invalid Choir aura receipts")


async def facts(state, *, queries=db_queries, conn=None):
    record = read_record(state)
    if record is None:
        return None
    validate(state)
    source = owner(state)
    assert source is not None
    phase = record["phase"]
    result = {
        "phase": phase,
        "cue": "Every voice may be false. The hum carries familiar voices, each a little wrong.",
        "targeting_guidance": "Memory Predator favors strong fear, grief, love, or rage. The DM chooses; speak Stolen Melody in the stolen voice.",
    }
    if phase == "search":
        result.update(
            search_target_id=SEARCH_TARGET,
            search_actions=[
                {"type": "interact", "action": action, "target_id": SEARCH_TARGET, "skill": skill, "dc": 18}
                for action, skill in SEARCH_ACTIONS.items()
            ],
        )
    elif phase == "exposed":
        allowed = [t for t in DAMAGE_TYPES if t not in source.damage_affinities.get("immune", [])]
        spell_ids = engine_damage_spell_ids(allowed)
        result.update(
            core_id=source.id,
            engine_damage_spell_ids=spell_ids,
            engine_damage_spell_exceptions=await _spell_exceptions(
                state, spell_ids, allowed, queries=queries, conn=conn
            ),
            core_defenses={
                "ac": 18,
                "hp_pool": 200,
                "allowed_damage": allowed,
                "vulnerable_to": list(source.damage_affinities.get("vulnerable", [])),
                "no_touch_grapple_restraint": True,
            },
            cue=exposure_cue(state, source),
        )
    else:
        result["cue"] = source.catalog_narration["death_cue"]
    return result


def exposure_cue(state, source):
    from combat_spatial import position

    listener = next(p for p in state.participants if p.type == "player")
    origin, core = position(state.spatial, listener.id), position(state.spatial, source.id)
    directions = []
    for axis, positive, negative in (("x", "east", "west"), ("y", "north", "south"), ("z", "above", "below")):
        delta = core[axis] - origin[axis]
        if delta:
            directions.append(f"{abs(delta):g} feet {positive if delta > 0 else negative}")
    direction = ", ".join(directions) or "at your position"
    return f"The layered voices converge on one pulsing note, {direction}. Strike the exposed resonance core."


def guard_declaration(state, actor_id, declaration):
    source = owner(state)
    record = read_record(state)
    if source is None or record is None or actor_id == source.id:
        return
    targets = declaration.target_ids or [declaration.target_id]
    if declaration.type is DeclarationType.INTERACT and declaration.action in SEARCH_ACTIONS:
        if declaration.target_id != SEARCH_TARGET or record["phase"] != "search":
            raise ValueError("Choir search requires its visible sound in Search")
        return
    if any(target in {source.id, SEARCH_TARGET, f"{source.id}_core"} for target in targets):
        if declaration.type is DeclarationType.MANEUVER:
            raise ValueError("The Choir has no physical form to grapple, restrain or shove")
        if record["phase"] != "exposed" or SEARCH_TARGET in targets:
            raise ValueError("The hidden Choir core must first be discovered with a declared search")
        if declaration.type is DeclarationType.ABILITY and declaration.action in {
            "arcane_frost_touch",
            "divine_revivify",
            "primal_healing_touch",
        }:
            raise ValueError("The Choir cannot be targeted by touch spells")


def guard_damage(combat_state, attacker, target, attack_result):
    if is_family_owner(KEY, target.creature_id) and (record := read_record(combat_state)) is not None:
        if not target.damage_affinities.get("immune"):
            raise ValueError("Choir damage traits missing: reset/reseed old snapshots")
        if record["phase"] != "exposed":
            if attacker.id != target.id:
                raise ValueError("Choir core must be exposed before damage")
            attack_result = replace(attack_result, damage=0)
    return attack_result


def turn_refusal(state: CombatState, target: CombatParticipant) -> str | None:
    record = read_record(state)
    if record and target.id == record["owner_id"] and record["phase"] != "exposed":
        return "The Choir's core is hidden."
    return None


def stale_reason(state, actor_id, declaration):
    source = owner(state)
    record = read_record(state)
    if source is None or record is None or actor_id == source.id:
        return None
    if (
        declaration.type is DeclarationType.INTERACT
        and declaration.action in SEARCH_ACTIONS
        and declaration.target_id == SEARCH_TARGET
        and record["phase"] != "search"
    ):
        return "The Choir search was already completed"
    targets = declaration.target_ids or [declaration.target_id]
    if record["phase"] == "destroyed" and source.id in targets:
        return "The Choir core was already destroyed"
    return None


async def resolve_search(session, state, actor, declaration, *, queries, conn, progress=None) -> dict:
    return await search(
        session,
        state,
        actor,
        declaration,
        queries=queries,
        conn=conn,
        progress=progress.scope("choir_search") if progress is not None else None,
    )


async def search(session, state, actor, declaration, *, queries, conn, progress=None):
    guard_declaration(state, actor.id, declaration)
    skill = SEARCH_ACTIONS[declaration.action]

    async def roll():
        player = await queries.get_player(actor.id, conn=conn, for_update=True)
        if player is None:
            raise ValueError(f"Missing Choir search actor {actor.id!r}")
        return check_resolution.resolve_skill_check_dc(
            condition_voice_rules.roll_data(player, state, actor.id),
            skill,
            18,
            ally_present=session.allies_present_for(actor.id),
            hearing_only=skill == "perception",
            **await check_skill.skill_context(
                session, player, skill, player_id=actor.id, conn=conn, combat_state=state
            ),
        )

    result = await progress.skill(session, actor.id, roll) if progress is not None else await roll()
    if result is None:
        return {}

    import conditions

    actor.conditions = conditions.remove_conditions(actor.conditions, result.consumed_conditions)
    if result.success:
        state.family_records[KEY]["phase"] = "exposed"
    packet = {
        "actor_id": actor.id,
        "resolved": True,
        "declaration_type": "interact",
        "action": declaration.action,
        "skill": skill,
        "dc": result.dc,
        "roll": result.roll,
        "modifier": result.modifier,
        "total": result.total,
        "success": result.success,
        "auto_fail": result.auto_fail,
        "choir": await facts(state, queries=queries, conn=conn),
        **({"gift_name": result.gift_name} if result.gift_name else {}),
    }
    return packet


def destroyed(state):
    source = owner(state)
    if source is None or not source.hollow_death_resolved:
        return
    record = state.family_records[KEY]
    record["phase"] = "destroyed"
    ledger = record["silences"]
    silences = {key: effect for key, effect in ledger.items() if effect["source_id"] == source.id}
    for zone_id, effect in silences.items():
        state.spatial["zones"].pop(zone_id)
        state.spatial["locations"].pop(effect["center_id"])
        del ledger[zone_id]
    state.spatial["zones"] = {
        key: zone for key, zone in state.spatial["zones"].items() if zone.get("center_id") != source.id
    }
    from choir_effects import clear_suppression

    clear_suppression(source)
    for actor in state.participants:
        actor.conditions = [condition for condition in actor.conditions if condition.get("source") != source.id]


async def turn_start(
    session, state, actor, *, conn, concentration_break_mod, progress=None, sink=None, queries=db_queries
):
    record = read_record(state)
    if record is None or record["phase"] == "destroyed":
        return None
    from condition_restrictions import cannot_act

    source = owner(state)
    assert source is not None
    if actor is None or actor.id == source.id or actor.is_fallen or actor.is_dead or cannot_act(actor.conditions):
        return None
    receipts = record["aura_receipts"]
    if receipts.get(actor.id) == state.round_number:
        return None
    import check_resolution_save
    import combat_spatial

    if not combat_spatial.inside(
        combat_spatial.position(state.spatial, source.id),
        combat_spatial.position(state.spatial, actor.id),
        600,
    ):
        receipts[actor.id] = state.round_number
        return None
    save = await packet_save(
        progress,
        session,
        actor.id,
        "Aura of Lost Voices",
        partial(
            check_resolution_save.roll_participant_save,
            actor,
            "wisdom",
            15,
            "Aura of Lost Voices",
            bonus_dice_eligible=False,
            combat_state=state,
            originating_participant_id=source.id,
        ),
        state=state,
        conn=conn,
        queries=queries,
    )
    if save is None:
        return None
    receipts[actor.id] = state.round_number
    broken = None
    if (
        not save.success
        and actor.type == "player"
        and session.member_state(actor.id).concentration.spell_id is not None
    ):
        broken = await concentration_break_mod.end_concentration(session, actor.id, combat_state=state, conn=conn)
    aura = {
        "actor_id": actor.id,
        "dc": 15,
        "concentration_broken": broken,
        "cue": "Lost voices tug at your focus.",
    }
    if sink is not None:
        await emit_or_publish(
            sink,
            session.room,
            E.DICE_ROLL,
            build_saving_throw_dice_roll_payload(save, roller_id=actor.id, roll_type="choir_aura", **aura),
            event_bus=session.event_bus,
        )
    save_fields = save.receipt_fields(actor.id)
    del save_fields["roll"], save_fields["total"]
    return {**save_fields, **aura}


def engine_damage_spell_ids(allowed):
    import spells

    return [
        spell.id
        for source in ("arcane", "divine", "primal")
        for spell in spells.get_spells_by_source(source)
        if spell.combat_damage and any(c["damage_type"] in allowed for c in spell.combat_damage.get("components", []))
    ]


async def _spell_exceptions(state, spell_ids, allowed, *, queries, conn):
    exceptions = {}
    for participant in state.participants:
        if participant.type not in ("player", "temporary_hollowed"):
            continue
        player = await queries.get_player(participant.id, conn=conn)
        if player is None:
            raise ValueError(f"Missing Choir spell caster {participant.id!r}")
        blocked = [
            spell_id
            for spell_id in spell_ids
            if (override := spell_damage_type_override(player, spell_id)) is not None and override not in allowed
        ]
        if blocked:
            exceptions[participant.id] = blocked
    return exceptions
