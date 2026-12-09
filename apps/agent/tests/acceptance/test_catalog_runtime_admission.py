"""Post-seed corruption is rejected at the agent CLI preflight boundary."""

import json
import logging

import asyncpg
import pytest

from production_preflight import production_preflight


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "table, row_id, patch, pointer, diagnostic",
    [
        ("archetypes", "warrior", "schema_probe", "/hp/category", None),
        ("archetype_abilities", "warrior_devastating_strike", 7, "/name", None),
        ("archetype_milestones", "warrior_identity", "false", "/patron_deferred", None),
        ("mentor_variants", "warrior_cleaving_blow_drathian", 7, "/cultural_attribution", None),
        ("role_archetypes", "merchant_general_goods", "ROLE_?", "/voice_id", None),
        ("companions", "companion_kael", "false", "/non_verbal", None),
        ("companions", "companion_kael", {"trustedd": ["A clue"]}, "/relationship_unlocks", None),
        ("archetype_abilities", "mage_arcane_bolt", "elective", "/ability_type", None),
        ("archetype_abilities", "mage_arcane_bolt", {"stamina": 1, "focus": 0, "scaling": None}, "/cost", None),
        ("archetype_abilities", "warrior_unstoppable_charge", None, "/applies_condition", None),
        ("archetype_milestones", "warrior_identity", 10, "/level", None),
        ("archetype_milestones", "warrior_identity", [], "/specialization_options", None),
        ("archetype_milestones", "cleric_identity", False, "/patron_deferred", "/specialization_options"),
        ("archetype_milestones", "warrior_power", None, "/grant", None),
        ("archetype_milestones", "warrior_power", True, "/patron_deferred", None),
        ("spells", "arcane_frost_touch", 7, "/audio_cue", None),
        ("god_agent_state", "veythar", "schema_probe", "/layer_4_synergy_matrix/mage/clauses/0/status", None),
        ("engine_implementations", "engine_implementations", 7, "/kaelen_iron_resolve", None),
        ("unbound", "unbound", True, "/autonomy_actions/0/amount", None),
        ("racial_resonance_bonuses", "human", True, "/modifiers/decay_bonus", None),
        ("god_agent_state", "veythar", " ", "/whisper_profile/displeasure_prompt", None),
        ("spells", "arcane_frost_touch", "arcane_hold_person", "/id", None),
        ("god_agent_state", "veythar", "another_god", "/god_id", None),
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
    pk = "god_id" if table == "god_agent_state" else "id"
    catalog = "gods" if table == "god_agent_state" else table
    connection = await asyncpg.connect(reset_db_pool)
    try:
        original = await connection.fetchval(f"SELECT data FROM {table} WHERE {pk} = $1", row_id)
        assert original is not None
        try:
            corrupt = json.loads(original)
            if table == "racial_resonance_bonuses" and pointer == "/id":
                corrupt["modifiers"] = {"primal_reduction": 1}
            target = corrupt
            *parents, field = pointer[1:].split("/")
            for part in parents:
                target = target[int(part) if isinstance(target, list) else part]
            target[int(field) if isinstance(target, list) else field] = patch
            await connection.execute(f"UPDATE {table} SET data = $2 WHERE {pk} = $1", row_id, json.dumps(corrupt))
            with caplog.at_level(logging.INFO, logger="divineruin.preflight"), pytest.raises(SystemExit) as refusal:
                await production_preflight("agent")
            assert refusal.value.code == 1
            assert f"Content preflight failed: {catalog}.json: {row_id}: {diagnostic or pointer}:" in caplog.text
            assert "preflight complete" not in caplog.text
        finally:
            await connection.execute(f"UPDATE {table} SET data = $2 WHERE {pk} = $1", row_id, original)
    finally:
        await connection.close()
