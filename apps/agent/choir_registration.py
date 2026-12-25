"""Register the Choir encounter family."""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

from encounter_family_content import CreatureRules
from encounter_places import AtPlace, FamilyPlaces, deferred

if TYPE_CHECKING:
    from encounter_registry import EncounterFamily

CREATURE_RULES = CreatureRules(
    condition_immunities=(("grappled", "No Physical Form"), ("restrained", "No Physical Form")),
    executed_action_names=("No Physical Form", "Aura of Lost Voices", "Resonance Core"),
    executed_action_kinds=("silence", "spell_redirect"),
    executes_resolution=True,
    deferred_kind_descriptions=(("charm", "The DM speaks in the stolen voice."),),
    hollow_metadata_executed=True,
)


PLACES = FamilyPlaces(
    location_facts=AtPlace(deferred(lambda: import_module("choir_scene"), "facts"), tags=("choir",)),
)


def register(*, owner_id: str, template_ids: tuple[str, ...], creature_rules: CreatureRules) -> EncounterFamily:
    import choir_actions
    import choir_effects
    import choir_encounter
    import choir_patron_strikes
    import choir_reaction
    import choir_scene
    from encounter_action_registry import EncounterActions, EncounterSearch
    from encounter_check_registry import EncounterDiscovery
    from encounter_effect_registry import EncounterEffects
    from encounter_registry import EncounterFamily
    from encounter_turn_registry import EncounterTurns

    kinds = ("charm", "silence")
    return EncounterFamily(
        creature_rules=creature_rules,
        key=choir_encounter.KEY,
        spatial_zone_kinds=("silence",),
        places=PLACES,
        effects=EncounterEffects(
            verdict_refusal=choir_patron_strikes.verdict_refusal,
            wrath_exclusions=choir_patron_strikes.wrath_exclusions,
            guard_damage=choir_encounter.guard_damage,
            destroyed=choir_scene.after_destruction,
            turn_refusal=choir_encounter.turn_refusal,
        ),
        turns=EncounterTurns(
            turn_start=choir_scene.turn_start,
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
            discovery=EncounterDiscovery(
                choir_scene.discovery_targets,
                "Choir discovery requires a declared Interact search action.",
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
        check_data=choir_scene.check_data,
        preflight=choir_scene.preflight,
        initialize=choir_scene.initialize,
        initialize_priority=10,
        start=choir_scene.start,
        start_stage="after_scene",
        start_priority=10,
        end=choir_scene.end,
        end_stage="after_settlement",
        validate_record=choir_effects.validate_data,
        scene_facts=choir_encounter.facts,
        settlement_cue_required=True,
        summary_label="Choir encounter",
        summary_priority=30,
        summarize_null=True,
        validate=(choir_encounter.validate,),
    )
