"""Register the Still encounter family."""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

from encounter_family_content import CreatureRules
from encounter_places import AtPlace, FamilyPlaces, deferred
from still_action_contracts import STILL_ACTION_CONTRACT, STILL_ZONE_KINDS

if TYPE_CHECKING:
    from encounter_registry import EncounterFamily

CREATURE_RULES = CreatureRules(all_effects_executed=True, action_contract=STILL_ACTION_CONTRACT)


STILL_TAGS = ("still",)

PLACES = FamilyPlaces(
    location_facts=AtPlace(deferred(lambda: import_module("still_scene"), "facts"), tags=STILL_TAGS),
    entry=AtPlace(deferred(lambda: import_module("still_scene"), "enter_location"), tags=STILL_TAGS),
    arrival=AtPlace(deferred(lambda: import_module("still_scene"), "arrival"), tags=STILL_TAGS),
    departure_guard=AtPlace(deferred(lambda: import_module("still_charm"), "require_departure"), tags=STILL_TAGS),
)


def register(*, owner_id: str, template_ids: tuple[str, ...], creature_rules: CreatureRules) -> EncounterFamily:
    import still_actions
    import still_charm
    import still_dwell
    import still_encounter
    import still_illusions
    import still_patron_strikes
    import still_scene
    from encounter_action_registry import EncounterActions, EncounterSearch
    from encounter_check_registry import DiscoveryInvestigation, EncounterDiscovery
    from encounter_effect_registry import EncounterEffects
    from encounter_registry import EncounterFamily
    from encounter_state_registry import EncounterMaintenance, PersistedCondition
    from encounter_turn_registry import EncounterTurns

    return EncounterFamily(
        creature_rules=creature_rules,
        key=still_encounter.KEY,
        places=PLACES,
        effects=EncounterEffects(
            verdict_refusal=still_patron_strikes.verdict_refusal,
            wrath_exclusions=still_patron_strikes.wrath_exclusions,
            target_alias=still_encounter.owner_alias,
            guard_target=still_encounter.guard_target,
            record_attack=still_encounter.record_attack,
            preserves_charm=still_encounter.is_owner,
            extra_vulnerability=still_encounter.extra_vulnerability,
            after_damage=still_encounter.after_damage,
            protected_ids=still_encounter.protected_ids,
            hidden_ids=still_encounter.hidden_ids,
        ),
        turns=EncounterTurns(round_wrap=still_illusions.generate),
        actions=EncounterActions(
            action_auto_hits=still_actions.action_auto_hits,
            actions_hidden=still_encounter.dormant,
            recharge_eligible=still_encounter.recharge_eligible,
            priority=10,
            early_declaration=still_encounter.guard_declaration,
            special_kinds=(*STILL_ZONE_KINDS, "attack"),
            ability_kinds=STILL_ZONE_KINDS,
            targetless_kinds=STILL_ZONE_KINDS,
            non_executable_kinds=("illusion",),
            special=still_actions.resolve_special,
            search=EncounterSearch(
                tuple(still_encounter.SEARCH_ACTIONS), still_encounter.SEARCH_TARGET, still_encounter.resolve_search
            ),
            discovery=EncounterDiscovery(
                still_illusions.discovery_targets,
                "Still discovery requires a declared Interact search action.",
                DiscoveryInvestigation(still_illusions.ID_PREFIX, still_illusions.investigate),
            ),
            range_check=still_actions.owner_range_refusal,
        ),
        owner_id=owner_id,
        template_ids=template_ids,
        lifecycle_priority=30,
        legacy_keys=("still_encounter",),
        legacy_participant_keys={"still_dormant": "096"},
        validate_participant_mark=still_encounter.validate_mark,
        preflight=still_scene.preflight,
        initialize=still_encounter.initialize,
        initialize_priority=20,
        start=still_scene.start,
        start_stage="before_scene",
        start_priority=10,
        end=still_scene.end,
        end_stage="before_settlement",
        facts=still_encounter.facts,
        persisted_conditions=(PersistedCondition("charmed", still_charm.read, still_charm.clear),),
        resurrection_flag_prefixes=(still_charm.CHARM_PREFIX, still_charm.DWELL_PREFIX),
        maintenance=EncounterMaintenance(still_dwell.advance, still_dwell.TIMER_FALLBACK_SECS),
        settlement_facts=still_encounter.settlement_facts,
        settlement_cue_required=True,
        declare_facts=True,
        summary_label="Still encounter",
        summary_priority=20,
        validate=(still_encounter.validate,),
    )
