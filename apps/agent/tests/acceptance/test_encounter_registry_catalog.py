"""Seeded encounter families are admitted before gameplay starts."""

import asyncio
import json
import logging
import sys
from pathlib import Path

import asyncpg
import pytest
from acceptance.test_architect_fight import fight as fight
from acceptance.test_architect_fight import isolated_content_cache as isolated_content_cache
from acceptance.test_architect_fight import mock_combat_agent_factory as mock_combat_agent_factory

import db_mutations
from production_preflight import production_preflight

pytestmark = pytest.mark.pack_acceptance


@pytest.mark.parametrize(
    "creature, selector, diagnostic",
    [
        (
            "hollow_architect",
            "unknown_encounter_family",
            "unknown encounter_families reference 'unknown_encounter_family'",
        ),
        ("hollow_architect", None, "expected 'architect'"),
        ("hollow_shadeling", "architect", "belongs to 'hollow_architect'"),
    ],
)
async def test_startup_refuses_invalid_family(
    reset_db_pool: str,
    caplog: pytest.LogCaptureFixture,
    creature: str,
    selector: str | None,
    diagnostic: str,
) -> None:
    connection = await asyncpg.connect(reset_db_pool)
    try:
        original = await connection.fetchval("SELECT data FROM creatures WHERE id = $1", creature)
        assert original is not None
        altered = json.loads(original)
        if selector is None:
            altered.pop("encounter_family", None)
        else:
            altered["encounter_family"] = selector
        await connection.execute("UPDATE creatures SET data = $2 WHERE id = $1", creature, json.dumps(altered))
        try:
            with (
                caplog.at_level(logging.INFO, logger="divineruin.preflight"),
                pytest.raises(SystemExit) as refusal,
            ):
                await production_preflight("agent")
            assert refusal.value.code == 1
            assert f"creatures.json: {creature}: /encounter_family:" in caplog.text
            assert diagnostic in caplog.text
            assert "preflight complete" not in caplog.text
        finally:
            await connection.execute("UPDATE creatures SET data = $2 WHERE id = $1", creature, original)
    finally:
        await connection.close()


async def test_fresh_process_loads_pack_hooks_before_restoring_snapshots(fight) -> None:
    state = await fight.reload()
    retained = state.to_dict()
    owner_id = retained["architect_encounter"]["owner_id"]

    corrupt = state.to_dict()
    corrupt["participants"] = [row for row in corrupt["participants"] if row["id"] != owner_id]
    corrupt["initiative_order"].remove(owner_id)
    corrupt["spatial"]["positions"].pop(owner_id)
    corrupt["spatial"]["speeds"].pop(owner_id)
    zones = corrupt["spatial"]["zones"]
    corrupt["spatial"]["zones"] = {key: zone for key, zone in zones.items() if zone["center_id"] != owner_id}
    for area in corrupt["spatial"]["movement_areas"].values():
        area["excluded_actor_ids"] = [actor for actor in area["excluded_actor_ids"] if actor != owner_id]
    corrupt.pop("round_checkpoints")
    corrupt["combat_id"] += "_owner_missing"

    legacy = state.to_dict()
    legacy.pop("architect_encounter")
    legacy["encounter_id"] = "ordinary"
    owner = next(row for row in legacy["participants"] if row["id"] == owner_id)
    owner["creature_id"] = "hollow_knight"
    owner.pop("legendary")
    owner["legendary_actions"] = 0
    legacy.pop("legendary_continuation")
    legacy.pop("legendary_sequence")
    legacy.pop("round_checkpoints")
    legacy["combat_id"] += "_legacy"

    await db_mutations.save_combat_state(corrupt["combat_id"], corrupt)
    await db_mutations.save_combat_state(legacy["combat_id"], legacy)

    program = """
import asyncio
import sys

sys.path.insert(0, sys.argv[1])
import db
import db_mutations
from encounter_registry_catalog import load_encounter_families

async def restore():
    try:
        assert not any(name.startswith(("architect_", "choir_", "still_")) for name in sys.modules)
        await load_encounter_families()
        current = await db_mutations.load_combat_state(sys.argv[2])
        assert current is not None and current.architect_encounter["owner_id"] == sys.argv[5]
        try:
            await db_mutations.load_combat_state(sys.argv[3])
        except ValueError as error:
            assert "matching enemy owner" in str(error), error
        else:
            raise AssertionError("Restored an Architect record without its owner")
        legacy = await db_mutations.load_combat_state(sys.argv[4])
        assert legacy is not None and legacy.architect_encounter is None
    finally:
        await db.close_all()

asyncio.run(restore())
"""
    child = await asyncio.create_subprocess_exec(
        sys.executable,
        "-I",
        "-c",
        program,
        str(Path(__file__).resolve().parents[2]),
        state.combat_id,
        corrupt["combat_id"],
        legacy["combat_id"],
        owner_id,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    output, _ = await child.communicate()
    assert child.returncode == 0, output.decode()
