"""Register the Architect encounter family."""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

from architect_legendary_bindings import LEGENDARY_ACTIONS
from encounter_family_content import CreatureRules
from encounter_places import AtPlace, FamilyPlaces, deferred

if TYPE_CHECKING:
    from encounter_registry import EncounterFamily

ENTOMB = "Entomb"

CREATURE_RULES = CreatureRules(
    durationless_conditions=((ENTOMB, "restrained"),),
    legendary_bindings=tuple(LEGENDARY_ACTIONS.items()),
    executed_action_names=(
        "Construct Slam",
        "Architect's Domain",
        "Incorporeal Movement",
        "Geometry Strike",
        ENTOMB,
        "Cathedral",
        "Summon Constructs",
        *reversed(LEGENDARY_ACTIONS.values()),
        "Reactive Architecture",
        "Legendary Resistance",
    ),
    hollow_metadata_executed=True,
)


PLACES = FamilyPlaces(
    location_facts=AtPlace(deferred(lambda: import_module("architect_scene"), "facts"), tags=("architect",)),
)


def register(*, owner_id: str, template_ids: tuple[str, ...], creature_rules: CreatureRules) -> EncounterFamily:
    import architect_actions
    import architect_constructs
    import architect_encounter
    import architect_entomb
    import architect_reaction
    import architect_reshape
    import architect_scene
    import architect_zero_hp
    from encounter_action_registry import EncounterActions, EncounterTerrain
    from encounter_effect_registry import Containment, EncounterEffects
    from encounter_registry import EncounterFamily
    from encounter_turn_registry import EncounterTurns
    from reshape_payloads import RECEIPT_KEY

    return EncounterFamily(
        creature_rules=creature_rules,
        key=architect_encounter.KEY,
        spatial_zone_kinds=("cathedral",),
        tidewalker_area_kinds=(architect_encounter.DOMAIN_KIND,),
        legendary_resistance=True,
        places=PLACES,
        effects=EncounterEffects(
            ac_bonus=architect_encounter.cathedral_bonus,
            save_modifier=architect_encounter.cathedral_bonus,
            containment=Containment(
                links=architect_entomb.chambers,
                validate_links=architect_entomb.validate_links,
                blocker=architect_entomb.blocker,
                unlink=architect_entomb.unlink,
                facts=architect_entomb.facts,
                source=architect_entomb.source,
                escape_dc=architect_entomb.ESCAPE_DC,
            ),
            destroyed=architect_zero_hp.after_destruction,
            participant_departing=architect_encounter.participant_departing,
        ),
        turns=EncounterTurns(
            turn_damage=architect_entomb.turn_damage,
            in_pit=architect_encounter.in_pit,
            climb_out=architect_encounter.climb_out,
            movement_structures=architect_encounter.movement_structures,
            defer_held_move_preflight=architect_encounter.defer_held_move_preflight,
            position_changed=architect_encounter.position_changed,
            move_end=architect_encounter.end_cathedral_after_move,
            expire_before_wrap=architect_reaction.expire_walls,
            advance_round=architect_constructs.expire,
            resolution_order=architect_constructs.resolution_order,
        ),
        actions=EncounterActions(
            priority=20,
            terrain=EncounterTerrain(
                receipt_key=RECEIPT_KEY,
                legendary_kinds=tuple(architect_reshape.LEGENDARY_ACTIONS),
                proposed_state=architect_reshape.proposed_state,
                prepare_legendary=architect_reshape.prepare_legendary,
                binds_legendary=architect_reshape.binds_legendary,
                valid_held_declaration=architect_reshape.valid_held_declaration,
                resolve=architect_reshape.resolve,
            ),
            pool_admission=architect_constructs.validate_declaration,
            special_kinds=(architect_constructs.KIND,),
            ability_kinds=(architect_constructs.KIND,),
            targetless_kinds=(architect_constructs.KIND,),
            special=architect_constructs.resolve_special,
            structure_target=architect_actions.allows_structure_target,
            area=architect_actions.prepare_area,
            weapon=architect_actions.resolve,
            weapon_refusal=architect_actions.slam_refusal,
            range_check=architect_entomb.range_check,
            condition_landing=architect_entomb.land_condition,
            automatic_hit=architect_actions.geometry_auto_hit,
            weapon_target=architect_reaction.weapon_target,
            weapon_claimed=architect_reaction.weapon_claimed,
            spell_projection=architect_reaction.spell_targets,
        ),
        owner_id=owner_id,
        template_ids=template_ids,
        lifecycle_priority=10,
        legacy_keys=("architect_encounter",),
        preflight=architect_scene.preflight,
        initialize=architect_encounter.initialize,
        initialize_priority=30,
        start=architect_scene.start,
        start_stage="before_scene",
        start_priority=20,
        end=architect_scene.end,
        end_stage="before_settlement",
        facts=architect_encounter.facts,
        summary_label="Architect encounter",
        summary_priority=10,
        early_validate=architect_encounter.validate,
        validate=(architect_actions.validate_continuations,),
    )
