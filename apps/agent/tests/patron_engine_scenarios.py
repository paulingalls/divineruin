from acceptance.test_common_bond_crafting import SCENARIOS as common_bond_crafting
from acceptance.test_fence_sale_synergy import SCENARIOS as honest_hustle
from acceptance.test_kismet_promised_hour import SCENARIOS as promised_hour
from acceptance.test_marshal_rally import SCENARIOS as rally_at_dawn
from acceptance.test_nythera_first_order import SCENARIOS as landfall_orders
from acceptance.test_nythera_unseen_coast import SCENARIOS as saltwind_casting
from acceptance.test_nythera_vessel import SCENARIOS as nythera_vessel
from acceptance.test_orenthel_guardian_ward import SCENARIOS as guardian_ward
from acceptance.test_orenthel_mage_warding import SCENARIOS as mage_warding
from acceptance.test_orenthel_undead_wrath import SCENARIOS as dawnward_strike
from acceptance.test_restoring_guard import SCENARIOS as restoring_guard
from acceptance.test_synergy_context import SCENARIOS as context_checks
from acceptance.test_turn_undead_hollow import SCENARIOS as absolute_authority
from acceptance.test_valdris_justice_at_stake import SCENARIOS as justice_at_stake
from acceptance.test_valdris_oath_breach import SCENARIOS as oath_breach
from acceptance.test_valdris_party_yield import SCENARIOS as measured_reprisal
from acceptance.test_valdris_sanctuary import SCENARIOS as lawful_command
from acceptance.test_valdris_witness import SCENARIOS as witness_shield
from combat.test_nythera_tidal_step import SCENARIOS as tidal_step
from combat.test_synergy_crit_edges import SCENARIOS as crit_edges
from combat.test_synergy_spell_edges import SCENARIOS as spell_edges
from combat.test_synergy_weapon_damage import SCENARIOS as weapon_damage
from test_cleansing_touch import SCENARIOS as cleansing_touch
from test_dawns_resilience import SCENARIOS as dawns_resilience
from test_encounter_facts_damage import SCENARIOS as encounter_facts
from test_encounter_facts_defense import SCENARIOS as defense
from test_encounter_facts_heal import SCENARIOS as appointed_mercy
from test_encounter_facts_outnumbered import SCENARIOS as outnumbered
from test_encounter_facts_renewal import SCENARIOS as renewal
from test_fallen_ally_guard import SCENARIOS as fallen_ally_guard
from test_heal_synergies import SCENARIOS as dawns_mercy
from test_heal_synergies_place import SCENARIOS as place_healing
from test_kaelen_war_songs import SCENARIOS as war_songs
from test_kismet_fate import SCENARIOS as lucky
from test_kismet_fate_callers import SCENARIOS as kismet
from test_kismet_foretold_words import SCENARIOS as foretold_words
from test_kismet_marshal_rally import SCENARIOS as rally
from test_kismet_oracle_twice_woven import SCENARIOS as twice_woven
from test_kismet_unravel_fate import SCENARIOS as unravel_fate
from test_marshal_death_save import SCENARIOS as marshal_death_save
from test_orenthel_inspire_heal import SCENARIOS as inspire_heal
from test_orenthel_song_of_rest import SCENARIOS as restoring_song
from test_patron_engine_beacon import SCENARIOS as beacon
from test_patron_engine_dawns_embrace import SCENARIOS as dawns_embrace
from test_patron_engine_death_ward import SCENARIOS as death_ward
from test_patron_engine_judgment import SCENARIOS as judgment
from test_patron_engine_kaelen import SCENARIOS as kaelen
from test_patron_engine_kindra import SCENARIOS as kindra
from test_patron_engine_kindra_craft import SCENARIOS as kindra_craft
from test_patron_engine_kindra_hearthfire_entry import SCENARIOS as hearthfire
from test_patron_engine_kindra_shield import SCENARIOS as kindra_shield
from test_patron_engine_mortaen import SCENARIOS as mortaen
from test_patron_engine_nythera import SCENARIOS as nythera
from test_patron_engine_nythera_tidewalker import SCENARIOS as tidewalker
from test_patron_engine_orenthel import SCENARIOS as orenthel
from test_patron_engine_syrath import SCENARIOS as syrath
from test_patron_engine_thyra import SCENARIOS as thyra
from test_patron_engine_thyra_bramble_wall import SCENARIOS as thyra_bramble_wall
from test_patron_engine_thyra_seasons import SCENARIOS as thyra_seasons
from test_patron_engine_thyra_wrath import SCENARIOS as thyra_wrath
from test_patron_engine_valdris import SCENARIOS as valdris
from test_patron_engine_valdris_verdict import SCENARIOS as valdris_verdict
from test_patron_engine_veythar_wellspring import SCENARIOS as wellspring
from test_patron_passives import SCENARIOS as passives
from test_patron_senses import SCENARIOS as senses
from test_syrath_two_round_veil import SCENARIOS as two_round_veil
from test_syrath_veiled_strike import SCENARIOS as veiled_strikes
from test_thyra_wild_shape import SCENARIOS as thyra_wild_shape
from test_veythar_cleric_arcana import SCENARIOS as arcane_revelation

ENGINE_SCENARIOS = {
    **unravel_fate,
    **valdris,
    **valdris_verdict,
    **absolute_authority,
    **wellspring,
    **arcane_revelation,
    **kindra,
    **context_checks,
    **honest_hustle,
    **kindra_craft,
    **common_bond_crafting,
    **hearthfire,
    **kindra_shield,
    **beacon,
    **dawns_mercy,
    **cleansing_touch,
    **place_healing,
    **dawns_resilience,
    **crit_edges,
    **encounter_facts,
    **defense,
    **fallen_ally_guard,
    **guardian_ward,
    **dawnward_strike,
    **lawful_command,
    **witness_shield,
    **measured_reprisal,
    **oath_breach,
    **justice_at_stake,
    **promised_hour,
    **marshal_death_save,
    **rally,
    **rally_at_dawn,
    **mage_warding,
    **foretold_words,
    **war_songs,
    **appointed_mercy,
    **renewal,
    **outnumbered,
    **judgment,
    **kaelen,
    **mortaen,
    **death_ward,
    **dawns_embrace,
    **nythera,
    **tidewalker,
    **tidal_step,
    **landfall_orders,
    **nythera_vessel,
    **saltwind_casting,
    **orenthel,
    **inspire_heal,
    **restoring_song,
    **restoring_guard,
    **syrath,
    **two_round_veil,
    **veiled_strikes,
    **thyra,
    **thyra_wild_shape,
    **thyra_seasons,
    **thyra_wrath,
    **thyra_bramble_wall,
    **kismet,
    **twice_woven,
    **lucky,
    **passives,
    **senses,
    **spell_edges,
    **weapon_damage,
}
