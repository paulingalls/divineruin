# proof-family: catalog-seeding
"""Post-seed corruption is rejected at the agent CLI preflight boundary."""

import json
import logging
from functools import partial
from uuid import uuid4

import asyncpg
import pytest
from acceptance.catalog_row_corruption import MISSING, corrupt_row

import prompt_world
from creature_catalog import encounter_template_summaries, query_creature_by_id, query_creatures_by_region
from db_content_queries import (
    get_errand_template,
    get_item,
    get_loot_table,
    get_material_definition,
    get_training_program,
    list_errand_templates,
    list_training_programs,
)
from inventory_pools import get_inventory_pools
from materials import get_material, list_materials
from pricing_queries import get_economy_pricing
from production_preflight import production_preflight
from quality_outcomes import get_quality_outcomes
from recipes import get_recipe, list_recipes
from world_schema import ContentSchemaError


def _hint_names(count: int) -> list[dict[str, str | bool]]:
    return [
        *({"name": f"Name {i}", "say": f"name {i}", "hint": True} for i in range(count)),
        {"name": "Unhinted", "say": "unhinted", "hint": False},
    ]


@pytest.mark.asyncio
async def test_agent_preflight_admits_sixty_hints(
    reset_db_pool: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("AGENT_ENV", raising=False)
    async with corrupt_row(reset_db_pool, "prompt_world", "prompt_world", "/names", _hint_names(60)):
        with prompt_world.cleared_prompt_world():
            await production_preflight("agent")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "table, row_id, patch, pointer, diagnostic",
    [
        ("voice_registry", "FIXTURE_GUIDE", MISSING, "/inworld_voice", None),
        ("voice_registry", "FIXTURE_KITE", "NonverbalProbe", "/inworld_voice", None),
        ("voice_registry", "FIXTURE_GUIDE", "Clive", "/inworld_voice", None),
        ("voice_registry", "FIXTURE_GUIDE", -0.21, "/rate_offset", None),
        ("voice_registry", "FIXTURE_GUIDE", True, "/rate_offset", None),
        ("voice_registry", "FIXTURE_GUIDE", -1, "/prompt_order", None),
        ("voice_registry", "FIXTURE_GUIDE", 35.5, "/prompt_order", None),
        ("voice_registry", "FIXTURE_GUIDE", "FIXTURE_LAMPLIGHTER", "/character_id", None),
        ("voice_registry", "DM_NARRATOR", MISSING, "/", "/character_id"),
        ("npcs", "fixture_guide", "FIXTURE_KITE", "/voice_id", None),
        (
            "npcs",
            "fixture_guide",
            {"07:00-22:00": "fixture_quay", "22:00-08:00": "fixture_quay"},
            "/schedule",
            "/schedule: '07:00-22:00' overlaps '22:00-08:00'",
        ),
        ("companions", "fixture_rook", "FIXTURE_KITE", "/voice_id", None),
        ("voice_registry", "FIXTURE_GUIDE", " ", "/inworld_voice", None),
        ("voice_registry", "FIXTURE_GUIDE", 0.5, "/rate_offset", None),
        ("npcs", "fixture_guide", "UNKNOWN_VOICE", "/voice_id", None),
        ("companions", "fixture_rook", "UNKNOWN_VOICE", "/voice_id", None),
        ("role_archetypes", "fixture_quay_vendor", "ROLE_UNKNOWN", "/voice_id", None),
        ("gods", "kaelen", "UNKNOWN_VOICE", "/whisper_profile/voice_character", None),
        ("settlement_templates", "frontier", "1.5", "/inventory_modifier", None),
        ("settlement_templates", "hamlet", True, "/role_counts/fixture_smith/min", None),
        ("settlement_templates", "default_names", " ", "/names/0", None),
        ("training_activity_types", "technique_base", "bad", "/first_half_min_seconds", None),
        ("settlement_templates", "default_names", ["Same", "Same"], "/surnames", None),
        ("settlement_templates", "hamlet", -1, "/role_counts/fixture_smith/max", None),
        ("settlement_templates", "hamlet", "other", "/kind", None),
        ("training_activity_types", "skill_practice", True, "/second_half_min_seconds", None),
        ("training_activity_types", "spell_minor", 0, "/cycles_required", None),
        ("combat_sounds", "combat_start_stinger", True, "/schema_typo", None),
        ("action_sounds", "action_travel", True, "/schema_typo", None),
        ("prompt_world", "prompt_world", " ", "/title", None),
        ("prompt_world", "prompt_world", MISSING, "/ambient_idle_chatter", None),
        ("prompt_world", "prompt_world", "not an array", "/ambient_idle_chatter", None),
        ("prompt_world", "prompt_world", [], "/ambient_idle_chatter", None),
        ("prompt_world", "prompt_world", [42], "/ambient_idle_chatter", "/ambient_idle_chatter/0"),
        ("prompt_world", "prompt_world", [" "], "/ambient_idle_chatter", "/ambient_idle_chatter/0"),
        ("prompt_world", "prompt_world", [], "/names", "/names: [] should be non-empty"),
        (
            "prompt_world",
            "prompt_world",
            [{"name": " ", "say": "name", "hint": False}],
            "/names",
            "/names/0/name: ' ' does not match",
        ),
        (
            "prompt_world",
            "prompt_world",
            [{"name": "Name", "say": "name", "hint": 1}],
            "/names",
            "/names/0/hint: 1 is not of type 'boolean'",
        ),
        (
            "prompt_world",
            "prompt_world",
            [{"name": "Name", "say": "name", "hint": True}, {"name": " NAME", "say": "naym", "hint": False}],
            "/names",
            "/names/1/name: duplicate name ' NAME'",
        ),
        (
            "prompt_world",
            "prompt_world",
            [{"name": "Name", "say": "name", "hint": False, "typo": True}],
            "/names",
            "/names/0/typo: unknown property",
        ),
        (
            "prompt_world",
            "prompt_world",
            _hint_names(61),
            "/names",
            "/names: Too many items match the given schema (expected at most 60)",
        ),
        *[
            pytest.param(
                "prompt_world",
                "prompt_world",
                [{"name": f"Neri{punctuation}Vos", "say": "name", "hint": False}],
                "/names",
                f"/names/0/name: 'Neri{punctuation}Vos' should not be valid under",
                id=f"name-punctuation-{ord(punctuation):04x}",
            )
            for punctuation in '.!?…–—"“”<>[]'
        ],
        *[
            (
                "prompt_world",
                "prompt_world",
                [{"name": name, "say": "name", "hint": False, **ipa}],
                "/names",
                f"/names/0/{field}: ",
            )
            for name, ipa, field in (
                ("Name", {"ipa": "neɪ m"}, "ipa"),
                ("Name", {"ipa": "neɪ/m"}, "ipa"),
                ("Two Names", {"ipa": "neɪm"}, "name"),
            )
        ],
        ("world_clock", "world_clock", -1, "/day_start_hour", None),
        ("world_clock", "world_clock", 24, "/day_start_hour", None),
        ("world_clock", "world_clock", 0, "/day_length_hours", None),
        ("world_clock", "world_clock", 0, "/season_length_days", None),
        ("world_clock", "world_clock", "48", "/day_length_hours", None),
        ("world_clock", "world_clock", 5, "/periods/dawn", None),
        ("world_clock", "world_clock", MISSING, "/periods/night", None),
        ("world_clock", "world_clock", "18", "/periods/night", None),
        ("world_clock", "world_clock", 24, "/periods/night", None),
        ("world_clock", "world_clock", 5, "/periods/morning", None),
        ("world_clock", "world_clock", 8, "/periods/afternoon", None),
        ("world_clock", "world_clock", 12, "/periods/dusk", None),
        ("world_clock", "world_clock", 16, "/periods/night", None),
        ("creation_offer", "creation_offer", "missing-race", "/offers/race/0", None),
        ("creation_offer", "creation_offer", "missing-class", "/offers/class/0", None),
        ("creation_offer", "creation_offer", "missing-deity", "/offers/deity/0", None),
        ("creation_offer", "creation_offer", "korath", "/default_race", None),
        ("creation_offer", "creation_offer", "valdris", "/default_patrons/warrior", None),
        ("creation_offer", "creation_offer", True, "/schema_typo", None),
        ("creation_offer", "creation_offer", ["x"], "/offers/background", None),
        ("archetypes", "warrior", "schema_probe", "/hp/category", None),
        ("archetypes", "warrior", MISSING, "/starting_kit/armor/item_id", None),
        ("archetype_abilities", "warrior_devastating_strike", 7, "/name", None),
        ("archetype_milestones", "warrior_identity", "false", "/patron_deferred", None),
        ("mentor_variants", "fixture_wide_swing", 7, "/cultural_attribution", None),
        ("role_archetypes", "fixture_quay_vendor", "ROLE_?", "/voice_id", None),
        ("companions", "fixture_rook", "false", "/non_verbal", None),
        ("companions", "fixture_rook", MISSING, "/idle_chatter", None),
        ("companions", "fixture_rook", "not an array", "/idle_chatter", None),
        ("companions", "fixture_rook", [], "/idle_chatter", None),
        ("companions", "fixture_rook", [42], "/idle_chatter", "/idle_chatter/0"),
        ("companions", "fixture_rook", [" "], "/idle_chatter", "/idle_chatter/0"),
        ("companions", "fixture_rook", MISSING, "/errand_frames", None),
        ("companions", "fixture_rook", "not an object", "/errand_frames", None),
        ("companions", "fixture_rook", {}, "/errand_frames", None),
        ("companions", "fixture_rook", {"scout": 42}, "/errand_frames", "/errand_frames/scout"),
        ("companions", "fixture_rook", {"scout": " "}, "/errand_frames", "/errand_frames/scout"),
        ("companions", "fixture_rook", {"trustedd": ["A clue"]}, "/relationship_unlocks", None),
        ("archetype_abilities", "mage_arcane_bolt", "elective", "/ability_type", None),
        ("archetype_abilities", "mage_arcane_bolt", {"stamina": 1, "focus": 0, "scaling": None}, "/cost", None),
        ("archetype_abilities", "warrior_unstoppable_charge", None, "/applies_condition", None),
        ("archetype_milestones", "warrior_identity", 10, "/level", None),
        ("archetype_milestones", "warrior_identity", [], "/specialization_options", None),
        ("archetype_milestones", "cleric_identity", False, "/patron_deferred", "/specialization_options"),
        ("archetype_milestones", "warrior_power", None, "/grant", None),
        ("archetype_milestones", "warrior_power", True, "/patron_deferred", None),
        ("spells", "arcane_frost_touch", 7, "/audio_cue", None),
        ("spells", "arcane_frost_touch", MISSING, "/voice_class", None),
        ("spells", "arcane_frost_touch", "targeted", "/voice_class", None),
        ("archetype_abilities", "mage_arcane_bolt", MISSING, "/voice_class", None),
        ("archetype_abilities", "mage_arcane_bolt", "both", "/voice_class", None),
        ("archetype_abilities", "warrior_devastating_strike", "spell", "/voice_class", None),
        ("gods", "kaelen", "schema_probe", "/layer_4_synergy_matrix/mage/clauses/0/status", None),
        ("engine_implementations", "engine_implementations", 7, "/kaelen_iron_resolve", None),
        ("unbound", "unbound", True, "/autonomy_actions/0/amount", None),
        ("racial_resonance_bonuses", "human", True, "/modifiers/decay_bonus", None),
        ("gods", "kaelen", " ", "/whisper_profile/displeasure_prompt", None),
        ("spells", "arcane_frost_touch", "arcane_hold_person", "/id", None),
        ("gods", "kaelen", "another_god", "/god_id", None),
        ("racial_resonance_bonuses", "human", "korath", "/id", None),
    ],
)
async def test_agent_preflight_names_invalid_seeded_row(
    reset_db_pool: str,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    table: str,
    row_id: str,
    patch: object,
    pointer: str,
    diagnostic: str | None,
) -> None:
    monkeypatch.delenv("AGENT_ENV", raising=False)
    command = "worker" if table == "training_activity_types" else "agent"
    async with corrupt_row(reset_db_pool, table, row_id, pointer, patch):
        with (
            prompt_world.cleared_prompt_world(),
            caplog.at_level(logging.INFO, logger="divineruin.preflight"),
            pytest.raises(SystemExit) as refusal,
        ):
            await production_preflight(command)
        assert refusal.value.code == 1
        location = f"Content preflight failed: {table}.json: {row_id}:"
        expected = diagnostic if diagnostic and ": " in diagnostic else f"{diagnostic or pointer}:"
        assert f"{location} {expected}" in caplog.text
        assert "preflight complete" not in caplog.text


@pytest.mark.asyncio
async def test_world_preflight_loads_only_world_clock(
    reset_db_pool: str,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.delenv("AGENT_ENV", raising=False)
    async with corrupt_row(reset_db_pool, "regions", "fixture_isle", "/name", 7):
        async with corrupt_row(reset_db_pool, "world_clock", "world_clock", "/day_start_hour", -1):
            with pytest.raises(SystemExit) as refusal:
                await production_preflight("world")
        assert refusal.value.code == 1
        assert "world_clock.json: world_clock: /day_start_hour:" in caplog.text
        await production_preflight("world")


@pytest.mark.asyncio
@pytest.mark.parametrize("identity", ["PROBE_lower", "PROBE_ONE1", "PROBE_EXCLAIM!"])
async def test_voice_preflight_refuses_incompatible_tag(
    reset_db_pool: str,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    identity: str,
) -> None:
    monkeypatch.delenv("AGENT_ENV", raising=False)
    connection = await asyncpg.connect(reset_db_pool)
    try:
        template = await connection.fetchval("SELECT data FROM voice_registry WHERE character_id = 'DM_NARRATOR'")
        row = {**json.loads(template), "character_id": identity, "inworld_voice": "TagGrammarProbe"}
        await connection.execute(
            "INSERT INTO voice_registry (character_id, data) VALUES ($1, $2)", identity, json.dumps(row)
        )
        with pytest.raises(SystemExit) as refusal:
            await production_preflight("agent")
        assert refusal.value.code == 1
        assert f"voice_registry.json: {identity}: /character_id: invalid dialogue tag" in caplog.text
    finally:
        await connection.execute("DELETE FROM voice_registry WHERE character_id = $1", identity)
        await connection.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "table, row_id, pointer, patch, reader, takes_id",
    [
        ("creatures", "hollow_wisp", "/schema_typo", True, query_creature_by_id, True),
        ("creatures", "hollow_wisp", "/schema_typo", True, partial(query_creatures_by_region, "fixture_isle"), False),
        (
            "creatures",
            "hollow_wisp",
            "/schema_typo",
            True,
            partial(encounter_template_summaries, {"region": "fixture_isle", "terrain": "forest"}, 3),
            False,
        ),
        ("loot_tables", "loot_hollow_drift", "/schema_typo", True, get_loot_table, True),
        ("items", "hollow_edge_blade", "/effects/0/magical", "true", get_item, True),
        ("recipes", "wooden_club", "/materials/0/quantity", 1.5, get_recipe, True),
        ("recipes", "wooden_club", "/materials/0/quantity", 1.5, list_recipes, False),
        ("quality_outcomes", "weapon", "/bonus_properties/0/description", 7, get_quality_outcomes, True),
        ("materials_catalog", "iron_ore", "/tier", True, get_material, True),
        ("materials_catalog", "iron_ore", "/tier", True, get_material_definition, True),
        ("materials_catalog", "iron_ore", "/tier", True, list_materials, False),
        (
            "inventory_pools",
            "fixture_smith_stock",
            "/tier_2_items/0/quantity_by_settlement/hamlet/0",
            True,
            get_inventory_pools,
            False,
        ),
        ("inventory_pools", "fixture_quality_stock", "/tier_3_items/0/presence_chance", 0, get_inventory_pools, False),
        (
            "inventory_pools",
            "fixture_quality_stock",
            "/tier_3_items/0/presence_chance",
            1.2,
            get_inventory_pools,
            False,
        ),
        ("inventory_pools", "fixture_hidden_stock", "/tier_3_items/0/quantity/0", 0, get_inventory_pools, False),
        (
            "inventory_pools",
            "fixture_supply_stock",
            "/tier_2_items/0/quantity_by_settlement/hamlet/0",
            -1,
            get_inventory_pools,
            False,
        ),
        (
            "inventory_pools",
            "fixture_supply_stock",
            "/tier_2_items/0/quantity_by_settlement/hamlet",
            MISSING,
            get_inventory_pools,
            False,
        ),
        (
            "inventory_pools",
            "fixture_supply_stock",
            "/tier_2_items/0/quantity_by_settlement/capital",
            [0, 0],
            get_inventory_pools,
            False,
        ),
        ("inventory_pools", "fixture_supply_stock", "/tier_2_items/0/price", 9, get_inventory_pools, False),
        ("inventory_pools", "fixture_quality_stock", "/tier_3_items/0/price", 9, get_inventory_pools, False),
        ("pricing", "economy", "/stock_modifiers/prosperous/tier_3_allowed", "false", get_economy_pricing, False),
        ("training_programs", "perception_drills", "/skill", 7, get_training_program, True),
        ("training_programs", "perception_drills", "/skill", 7, list_training_programs, False),
        ("errand_templates", "scout", "/valid_destinations/0", 7, get_errand_template, True),
        ("errand_templates", "scout", "/valid_destinations/0", 7, list_errand_templates, False),
    ],
)
async def test_reader_names_invalid_seeded_row(
    reset_db_pool: str,
    monkeypatch: pytest.MonkeyPatch,
    table: str,
    row_id: str,
    pointer: str,
    patch: object,
    reader,
    takes_id: bool,
) -> None:
    monkeypatch.setenv("CONTENT_CACHE_PREFIX", f"economy-admission:{uuid4()}")
    async with corrupt_row(reset_db_pool, table, row_id, pointer, patch) as connection:
        with pytest.raises(ContentSchemaError) as refusal:
            if reader is get_inventory_pools:
                await reader(conn=connection)
            elif takes_id:
                await reader(row_id)
            else:
                await reader()
    assert f"{table}.json: {row_id}: {pointer}:" in str(refusal.value)


async def test_loaded_voice_classes_change_combat_delivery(reset_db_pool: str) -> None:
    from unittest.mock import AsyncMock, Mock

    from combat.test_voice_condition_restrictions import charm_state
    from livekit.agents.llm import ToolError
    from sample_fixtures import make_context
    from test_spoken_ability_packets import activate

    import abilities
    import ability_tools
    import ability_variants
    import spells
    from combat_turn import _declare_phase_impl

    spell_id = "arcane_bolt"
    ability_id = "guardian_fortify"
    variant = ability_variants.get_variants_for_ability(ability_id)[0]
    declarations = {"player_1": {"type": "ability", "action": spell_id, "target_id": "other"}}
    context = make_context()
    context.userdata.combat_state = charm_state()
    mutations = Mock(save_combat_state=AsyncMock())
    assert await _declare_phase_impl(context, declarations, mutations=mutations)
    with pytest.raises(ToolError, match=r"silenced|speak"):
        await activate(
            ability_id,
            combat=True,
            source_silent=True,
            target_deaf=True,
            variant=variant.id,
            entry=ability_tools._request_ability_activation_unlocked,
        )
    try:
        async with (
            corrupt_row(reset_db_pool, "spells", spell_id, "/voice_class", "area"),
            corrupt_row(reset_db_pool, "archetype_abilities", ability_id, "/voice_class", "neither"),
        ):
            await spells.load_spells()
            await abilities.load_abilities()
            for form in (None, variant):
                packet, _, _ = await activate(
                    ability_id,
                    combat=True,
                    source_silent=True,
                    target_deaf=True,
                    variant=form.id if form else None,
                    entry=ability_tools._request_ability_activation_unlocked,
                )
                expected = form or abilities.get_ability(ability_id)
                assert packet["effect"] == expected.effect
                assert packet["deducted"] == {"stamina": expected.cost.stamina, "focus": expected.cost.focus}

            context.userdata.combat_state = charm_state()
            mutations.reset_mock()
            with pytest.raises(ToolError, match=r"[Cc]harmed"):
                await _declare_phase_impl(context, declarations, mutations=mutations)
            mutations.save_combat_state.assert_not_awaited()
    finally:
        await spells.load_spells()
        await abilities.load_abilities()
