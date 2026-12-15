"""Transfer the Choir lifecycle between active combat and the durable scene receipt."""

import json
from dataclasses import asdict
from hashlib import sha256

from livekit.agents.llm import ToolError

import ability_participant_registry
import choir_effects
import choir_encounter
import db_content_queries
import db_queries
import encounter_facts
from combat_participant import CombatParticipant
from combat_state import CombatState
from encounter_registry import EncounterFamily, is_family_owner, participant_map, scene_template_id
from participant_state_validation import validate_participant_maps


def key(location_id):
    return "choir_scene_" + sha256(location_id.encode()).hexdigest()[:16]


def read(player, location_id):
    raw = player.get("flags", {}).get(key(location_id))
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise ValueError("invalid Choir scene receipt")
    record = json.loads(raw)
    if not isinstance(record, dict) or record.get("location_id") != location_id:
        raise ValueError("invalid Choir scene location")
    if record.get("status") not in {"combat", "dormant", "destroyed"}:
        raise ValueError("invalid Choir scene status")
    if record.get("source_id") != key(location_id):
        raise ValueError("invalid Choir scene source")
    if record["status"] == "combat":
        if not isinstance(record.get("combat_id"), str) or set(record) != {
            "source_id",
            "location_id",
            "status",
            "combat_id",
        }:
            raise ValueError("invalid active Choir owner pointer")
    elif record["status"] == "dormant":
        prior = {"source_id", "location_id", "status", "owner", "phase", "round"}
        if set(record) not in (prior, prior | {"party_aggressors"}):
            raise ValueError("invalid retained Choir owner")
        # A receipt from before party_aggressors existed has unknown history; Verdict refuses on it.
        record["party_aggressors"] = encounter_facts.validate_history(record.get("party_aggressors"))
        if record["phase"] not in {"search", "exposed"} or type(record["round"]) is not int or record["round"] < 1:
            raise ValueError("invalid retained Choir phase")
        validate_participant_maps(
            record["owner"], record["round"], ability_participant_registry.participant_map, participant_map
        )
        source = CombatParticipant(**record["owner"])
        if (
            not is_family_owner(choir_encounter.KEY, source.creature_id)
            or source.hp_current <= 0
            or source.hollow_death_resolved
        ):
            raise ValueError("invalid retained Choir HP owner")
    elif set(record) != {"source_id", "location_id", "status"}:
        raise ValueError("invalid destroyed Choir receipt")
    return record


async def load(session, *, queries=db_queries, conn=None, location_id=None):
    location_id = location_id or session.location_id
    player = await queries.get_player(session.primary_player_id, conn=conn)
    if player is None:
        raise ValueError("missing Choir scene owner player")
    return read(player, location_id)


async def preflight(session, *, queries) -> dict | None:
    record = await load(session, queries=queries)
    if record is not None and record["status"] in {"destroyed", "combat"}:
        raise ToolError("This Choir source is already destroyed or owned by an active combat.")
    return record


async def start(session, state: CombatState, retained: dict | None, *, mutations, queries, conn) -> dict | None:
    source = choir_encounter.owner(state)
    encounter = choir_encounter.read_record(state)
    if source is None or encounter is None:
        raise ValueError("Choir start requires a source and an encounter record")
    player = await queries.get_player(session.primary_player_id, conn=conn, for_update=True)
    if read(player, state.location_id) != retained:
        raise ToolError("Choir source changed during entry; reload the scene.")
    if retained is not None:
        restored = CombatParticipant(**retained["owner"])
        restored.initiative = source.initiative
        if restored.id != source.id:
            raise ValueError("Choir re-entry changed owner identity")
        state.participants[state.participants.index(source)] = restored
        encounter["phase"] = retained["phase"]
        state.round_number = retained["round"]
        state.encounter_facts["party_aggressors"] = retained["party_aggressors"]
        choir_effects.exposure(state)
    combat_facts = await choir_encounter.facts(state, queries=queries, conn=conn)
    record = {
        "source_id": key(state.location_id),
        "location_id": state.location_id,
        "status": "combat",
        "combat_id": state.combat_id,
    }
    await mutations.set_player_flag(session.primary_player_id, key(state.location_id), json.dumps(record), conn=conn)
    return combat_facts


async def end(session, state, outcome, *, mutations, queries, conn):
    source = choir_encounter.owner(state)
    encounter = choir_encounter.read_record(state)
    if source is None or encounter is None:
        return
    choir_encounter.validate(state)
    if outcome == "victory" and encounter["phase"] != "destroyed":
        raise ToolError("The Choir core must be destroyed before victory.")
    player = await queries.get_player(session.primary_player_id, conn=conn, for_update=True)
    record = read(player, state.location_id)
    if record is None or record.get("combat_id") != state.combat_id:
        raise ValueError("Choir lifecycle lost its authoritative combat owner")
    result = {
        "source_id": key(state.location_id),
        "location_id": state.location_id,
        "status": "destroyed" if source.hollow_death_resolved else "dormant",
    }
    if result["status"] == "dormant":
        result.update(
            owner=asdict(source),
            phase=encounter["phase"],
            round=state.round_number,
            party_aggressors=state.encounter_facts["party_aggressors"],
        )
    await mutations.set_player_flag(session.primary_player_id, key(state.location_id), json.dumps(result), conn=conn)


async def check_data(session, player, *, queries=db_queries):
    if session.in_combat:
        return player
    record = (
        read(player, session.location_id)
        if session.acting_player_id == session.primary_player_id
        else await load(session, queries=queries)
    )
    if record is not None and record["status"] == "dormant":
        return {**player, "scene_disadvantage_skills": ["perception", "insight", "investigation"]}
    return player


async def facts(
    session, *, location: dict, queries=db_queries, content=db_content_queries, location_id: str | None = None
) -> dict | None:
    location_id = location_id or session.location_id
    if session.combat_state is not None and session.combat_state.location_id == location_id:
        return await choir_encounter.facts(session.combat_state, queries=queries)
    record = await load(session, queries=queries, location_id=location_id)
    if record is None:
        if "choir" not in location.get("tags", []):
            return None
        encounter_id = scene_template_id(choir_encounter.KEY)
        template = await content.get_encounter_template(encounter_id)
        if template is None:
            raise ValueError(f"Missing Choir encounter template: {encounter_id}")
        return {
            "encounter_id": encounter_id,
            "entry": f'enter_mode(mode="combat", encounter_id="{encounter_id}")',
            "cue": template["description"],
            "recommended_party_size": template["recommended_party_size"],
        }
    if record["status"] == "destroyed":
        return None
    if record["status"] == "combat":
        raise ValueError("Active Choir combat must be hydrated before scene narration")
    encounter_id = scene_template_id(choir_encounter.KEY)
    return {
        "phase": record["phase"],
        "source_id": record["source_id"],
        "cue": "Familiar voices drift through a wrong hum. Every voice here may be false.",
        "encounter_id": encounter_id,
        "entry": f'enter_mode(mode="combat", encounter_id="{encounter_id}")',
        "disadvantage_skills": ["perception", "insight", "investigation"],
    }


def _initialize(state: CombatState) -> None:
    choir_effects.exposure(state)
    choir_encounter.initialize(state)


async def _turn_start(session, state, actor, *, conn, queries, concentration_break_mod, sink, progress, held) -> bool:
    aura = (
        progress.scope("choir_aura")
        if progress is not None and (not held or choir_encounter.read_record(state) is not None)
        else None
    )
    await choir_encounter.turn_start(
        session,
        state,
        actor,
        conn=conn,
        queries=queries,
        concentration_break_mod=concentration_break_mod,
        sink=sink,
        progress=aura,
    )
    return aura is not None and aura.paused


def _after_destruction(state: CombatState, _target: CombatParticipant) -> None:
    if choir_encounter.read_record(state) is not None:
        choir_encounter.destroyed(state)


def register(*, owner_id: str, template_ids: tuple[str, ...]) -> EncounterFamily:
    import choir_actions
    import choir_reaction
    from encounter_action_registry import EncounterActions, EncounterSearch
    from encounter_effect_registry import EncounterEffects
    from encounter_turn_registry import EncounterTurns

    kinds = ("charm", "silence")
    return EncounterFamily(
        key=choir_encounter.KEY,
        spatial_zone_kinds=("silence",),
        effects=EncounterEffects(
            guard_damage=choir_encounter.guard_damage,
            destroyed=_after_destruction,
            turn_refusal=choir_encounter.turn_refusal,
        ),
        turns=EncounterTurns(
            turn_start=_turn_start,
            forced_movement=choir_effects.approach,
            movement_consumed=choir_effects.movement_consumed,
            speed_exempt=choir_effects.speed_exempt,
            advance_round=choir_effects.advance_round,
            after_move=choir_effects.exposure,
        ),
        actions=EncounterActions(
            priority=30,
            declaration=choir_encounter.guard_declaration,
            stale=choir_encounter.stale_reason,
            voice=choir_actions.guard_voice,
            special_kinds=kinds,
            ability_kinds=kinds,
            direct_line_kinds=kinds,
            kind_conditions=(("charm", "charmed"),),
            special=choir_actions.resolve_special,
            search=EncounterSearch(
                tuple(choir_encounter.SEARCH_ACTIONS), choir_encounter.SEARCH_TARGET, choir_encounter.resolve_search
            ),
            automatic_reaction=choir_reaction.automatic_reaction,
            spell_redirect=choir_reaction.effective_declaration,
            unavailable=choir_effects.unavailable_reason,
        ),
        hollow_reaction_subject=True,
        owner_id=owner_id,
        template_ids=template_ids,
        lifecycle_priority=20,
        legacy_keys=("choir_encounter", "choir_silences"),
        legacy_participant_keys={
            "choir_reaction": "096",
            "choir_silence_exposed": "096",
            "choir_suppression": "096",
            "choir_movement_round": "096",
        },
        participant_mark=choir_effects.produce_mark,
        validate_participant_mark=choir_effects.validate_mark,
        preflight=preflight,
        initialize=_initialize,
        initialize_priority=10,
        start=start,
        start_stage="after_lost_scout",
        start_priority=10,
        end=end,
        end_stage="after_settlement",
        validate_record=choir_effects.validate_data,
        scene_facts=choir_encounter.facts,
        settlement_cue_required=True,
        summary_label="Choir encounter",
        summary_priority=30,
        summarize_null=True,
        validate=(choir_encounter.validate,),
    )
