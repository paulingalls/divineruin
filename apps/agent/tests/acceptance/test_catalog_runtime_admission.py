"""Post-seed corruption is rejected at the agent CLI preflight boundary."""

import json
import logging

import asyncpg
import pytest

from production_preflight import production_preflight


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "table, row_id, patch, pointer",
    [
        ("archetypes", "warrior", {"hp": {"base": 12, "growth": 5, "category": "schema_probe"}}, "/hp/category"),
        ("archetype_abilities", "warrior_devastating_strike", {"name": 7}, "/name"),
        ("archetype_milestones", "warrior_identity", {"patron_deferred": "false"}, "/patron_deferred"),
        ("mentor_variants", "warrior_cleaving_blow_drathian", {"cultural_attribution": 7}, "/cultural_attribution"),
        ("role_archetypes", "merchant_general_goods", {"voice_id": "ROLE_?"}, "/voice_id"),
        ("companions", "companion_kael", {"non_verbal": "false"}, "/non_verbal"),
        ("companions", "companion_kael", {"relationship_unlocks": {"trustedd": ["A clue"]}}, "/relationship_unlocks"),
        ("archetype_abilities", "mage_arcane_bolt", {"ability_type": "elective"}, "/ability_type"),
        ("archetype_abilities", "mage_arcane_bolt", {"cost": {"stamina": 1, "focus": 0, "scaling": None}}, "/cost"),
        ("archetype_abilities", "warrior_unstoppable_charge", {"applies_condition": None}, "/applies_condition"),
        ("archetype_milestones", "warrior_identity", {"level": 10}, "/level"),
        ("archetype_milestones", "warrior_identity", {"specialization_options": []}, "/specialization_options"),
        ("archetype_milestones", "cleric_identity", {"patron_deferred": False}, "/specialization_options"),
        ("archetype_milestones", "warrior_power", {"grant": None}, "/grant"),
        ("archetype_milestones", "warrior_power", {"patron_deferred": True}, "/patron_deferred"),
    ],
)
async def test_agent_preflight_names_invalid_seeded_row(
    reset_db_pool: str,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    table: str,
    row_id: str,
    patch: dict,
    pointer: str,
) -> None:
    monkeypatch.delenv("AGENT_ENV", raising=False)
    connection = await asyncpg.connect(reset_db_pool)
    try:
        original = await connection.fetchval(f"SELECT data FROM {table} WHERE id = $1", row_id)
        assert original is not None
        try:
            await connection.execute(
                f"UPDATE {table} SET data = data || $2::jsonb WHERE id = $1", row_id, json.dumps(patch)
            )
            with caplog.at_level(logging.INFO, logger="divineruin.preflight"), pytest.raises(SystemExit) as refusal:
                await production_preflight("agent")
            assert refusal.value.code == 1
            assert f"Content preflight failed: {table}.json: {row_id}: {pointer}:" in caplog.text
            assert "preflight complete" not in caplog.text
        finally:
            await connection.execute(f"UPDATE {table} SET data = $2 WHERE id = $1", row_id, original)
    finally:
        await connection.close()
