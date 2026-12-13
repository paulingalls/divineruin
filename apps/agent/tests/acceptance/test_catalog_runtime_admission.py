"""Post-seed corruption is rejected at the agent CLI preflight boundary."""

import json
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from functools import partial
from typing import cast
from uuid import uuid4

import asyncpg
import pytest

import prompt_world
from aethos_clock import load_world_clock
from creation_subset import load_creation_offer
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

MISSING = object()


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
        ("companions", "fixture_rook", "FIXTURE_KITE", "/voice_id", None),
        ("voice_registry", "FIXTURE_GUIDE", " ", "/inworld_voice", None),
        ("voice_registry", "FIXTURE_GUIDE", 0.5, "/rate_offset", None),
        ("npcs", "fixture_guide", "UNKNOWN_VOICE", "/voice_id", None),
        ("companions", "fixture_rook", "UNKNOWN_VOICE", "/voice_id", None),
        ("role_archetypes", "fixture_quay_vendor", "ROLE_UNKNOWN", "/voice_id", None),
        ("god_agent_state", "kaelen", "UNKNOWN_VOICE", "/whisper_profile/voice_character", None),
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
        ("world_clock", "world_clock", -1, "/day_start_hour", None),
        ("world_clock", "world_clock", 24, "/day_start_hour", None),
        ("creation_offer", "creation_offer", "missing-race", "/offers/race/0", None),
        ("creation_offer", "creation_offer", "missing-class", "/offers/class/0", None),
        ("creation_offer", "creation_offer", "missing-deity", "/offers/deity/0", None),
        ("creation_offer", "creation_offer", "korath", "/default_race", None),
        ("creation_offer", "creation_offer", "valdris", "/default_patrons/warrior", None),
        ("creation_offer", "creation_offer", True, "/schema_typo", None),
        ("creation_offer", "creation_offer", ["x"], "/offers/background", None),
        ("archetypes", "warrior", "schema_probe", "/hp/category", None),
        ("archetypes", "warrior", "hide_armor", "/starting_kit/armor/item_id", None),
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
        ("god_agent_state", "kaelen", "schema_probe", "/layer_4_synergy_matrix/mage/clauses/0/status", None),
        ("engine_implementations", "engine_implementations", 7, "/kaelen_iron_resolve", None),
        ("unbound", "unbound", True, "/autonomy_actions/0/amount", None),
        ("racial_resonance_bonuses", "human", True, "/modifiers/decay_bonus", None),
        ("god_agent_state", "kaelen", " ", "/whisper_profile/displeasure_prompt", None),
        ("spells", "arcane_frost_touch", "arcane_hold_person", "/id", None),
        ("god_agent_state", "kaelen", "another_god", "/god_id", None),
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
    catalog = "gods" if table == "god_agent_state" else table
    command = "worker" if table == "training_activity_types" else "agent"
    async with corrupt_row(reset_db_pool, table, row_id, pointer, patch):
        with (
            prompt_world.cleared_prompt_world(),
            caplog.at_level(logging.INFO, logger="divineruin.preflight"),
            pytest.raises(SystemExit) as refusal,
        ):
            await production_preflight(command)
        assert refusal.value.code == 1
        assert f"Content preflight failed: {catalog}.json: {row_id}: {diagnostic or pointer}:" in caplog.text
        assert "preflight complete" not in caplog.text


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


@asynccontextmanager
async def corrupt_row(
    url: str,
    table: str,
    row_id: str,
    pointer: str,
    patch: object,
) -> AsyncIterator[asyncpg.Connection]:
    pk = {"god_agent_state": "god_id", "voice_registry": "character_id"}.get(table, "id")
    connection = await asyncpg.connect(url)
    try:
        original = await connection.fetchval(f"SELECT data FROM {table} WHERE {pk} = $1", row_id)
        assert original is not None
        if pointer == "/":
            try:
                await connection.execute(f"DELETE FROM {table} WHERE {pk} = $1", row_id)
                yield connection
            finally:
                await connection.execute(f"INSERT INTO {table} ({pk}, data) VALUES ($1, $2)", row_id, original)
            return
        corrupt = json.loads(original)
        if table == "racial_resonance_bonuses" and pointer == "/id":
            corrupt["modifiers"] = {"primal_reduction": 1}
        target = corrupt
        *parents, field = pointer[1:].split("/")
        for part in parents:
            target = target[int(part) if isinstance(target, list) else part]
        if patch is MISSING:
            cast(dict, target).pop(field, None)
        elif isinstance(target, list):
            target[int(field)] = patch
        else:
            target[field] = patch
        try:
            await connection.execute(f"UPDATE {table} SET data = $2 WHERE {pk} = $1", row_id, json.dumps(corrupt))
            yield connection
        finally:
            await connection.execute(f"UPDATE {table} SET data = $2 WHERE {pk} = $1", row_id, original)
            if table == "world_clock":
                await load_world_clock()
            if table == "creation_offer":
                await load_creation_offer()
    finally:
        await connection.close()


async def test_loaded_voice_classes_change_combat_delivery(reset_db_pool: str) -> None:
    from unittest.mock import AsyncMock, Mock

    from combat.test_voice_condition_restrictions import charm_state
    from livekit.agents.llm import ToolError
    from sample_fixtures import make_context
    from test_spoken_ability_packets import activate

    import abilities
    import ability_tools
    import mentor_variants
    import spells
    from combat_turn import _declare_phase_impl

    spell_id = "arcane_bolt"
    ability_id = "guardian_fortify"
    variant = mentor_variants.get_variants_for_ability(ability_id)[0]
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
