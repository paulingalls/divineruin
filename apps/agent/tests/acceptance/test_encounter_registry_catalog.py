"""Seeded encounter families are admitted before gameplay starts."""

import asyncio
import json
import logging
import sys
from dataclasses import replace
from pathlib import Path

import asyncpg
import pytest
from acceptance._encounter_registry_helpers import replace_family
from acceptance.mawling_harness import MawlingHarness
from acceptance.test_architect_fight import fight as fight
from acceptance.test_architect_fight import isolated_content_cache as isolated_content_cache
from acceptance.test_architect_fight import mock_combat_agent_factory as mock_combat_agent_factory

import architect_scene
import choir_scene
import db_mutations
import encounter_registry
from combat_fate_rolls import PacketRolls, PhaseRolls
from combat_participant import CombatParticipant
from combat_state import CombatState
from declarations import Declaration, DeclarationType
from encounter_action_registry import redirect_spell
from production_preflight import production_preflight
from session_data import SessionData

pytestmark = pytest.mark.pack_acceptance


def test_facts_order_is_independent_of_lifecycle() -> None:
    assert list(encounter_registry._installed()) == ["architect", "choir", "still"]
    assert [family.key for family in encounter_registry.fact_families()] == ["architect", "still", "choir"]


@pytest.mark.parametrize(
    "key, location",
    [
        ("architect", "ashmark_architect_works"),
        ("still", "ashmark_still"),
        ("choir", "ashmark_lost_voices"),
    ],
)
async def test_combat_query_reads_registered_facts(reset_db_pool, monkeypatch, key: str, location: str) -> None:
    harness = MawlingHarness()
    try:
        await harness.prepare((20,), companion=None, location=location)
        scene = await harness.command("enter_location", {"location_id": location})
        entry = await harness.command("enter_mode", {"mode": "combat", "encounter_id": scene[key]["encounter_id"]})
        query = {"kind": "combat"}
        expected = {**entry["spatial"], key: entry[key], "oath_choice": None}
        receipt = await harness.command("query_info", query)
        assert receipt == expected
        assert list(receipt) == list(expected)

        registered = next(family for family in encounter_registry.fact_families() if family.key == key)
        replacement = {**entry[key], "registered_probe": key}

        async def scene_facts(state, *, queries, conn) -> dict:
            return replacement

        if registered.scene_facts is not None:
            replace_family(monkeypatch, key, scene_facts=scene_facts)
        else:
            replace_family(monkeypatch, key, facts=lambda state: replacement)
        assert await harness.command("query_info", query) == {**expected, key: replacement}
    finally:
        await harness.close()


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


async def test_startup_refuses_two_spell_projection_providers(reset_db_pool, caplog, monkeypatch):
    architect = architect_scene.register()
    choir = choir_scene.register()
    duplicate = replace(choir, actions=replace(choir.actions, spell_projection=architect.actions.spell_projection))
    monkeypatch.setattr(choir_scene, "register", lambda: duplicate)

    with caplog.at_level(logging.INFO, logger="divineruin.preflight"), pytest.raises(SystemExit):
        await production_preflight("agent")
    assert "spell projection" in caplog.text
    assert "'architect'" in caplog.text and "'choir'" in caplog.text


@pytest.mark.parametrize("pause", [False, True])
async def test_spell_redirect_hooks_compose_in_priority_order(monkeypatch, pause):
    async def first(session, state, caster, declaration, **deps):
        deps["progress"].steps["targets"] = ["second"]
        return replace(declaration, target_id="second")

    async def second(session, state, caster, declaration, **deps):
        assert declaration.target_id == "second"
        assert "targets" not in deps["progress"].steps
        return None if pause else replace(declaration, target_id=caster.id)

    families = [architect_scene.register(), choir_scene.register()]
    for family, hook in zip(families, (first, second), strict=True):
        replacement = replace(family, actions=replace(family.actions, spell_redirect=hook))
        monkeypatch.setitem(encounter_registry._installed(), family.key, replacement)

    session = SessionData(player_id="caster", location_id="test")
    caster = CombatParticipant("caster", "Caster", "player", 10, 10, 10, 12)
    redirect_state = CombatState("redirects", [caster], [caster.id])
    progress = PacketRolls(PhaseRolls(), {}, None, None)
    declaration = Declaration(DeclarationType.ABILITY, action="arcane_bolt", target_id="first")
    result = await redirect_spell(
        session, redirect_state, caster, declaration, queries=None, conn=None, progress=progress, receipts=[]
    )
    assert result == (None if pause else replace(declaration, target_id=caster.id))


async def test_fresh_process_loads_pack_hooks_before_restoring_snapshots(fight) -> None:
    state = await fight.reload()
    retained = state.to_dict()
    owner_id = retained["family_records"]["architect"]["owner_id"]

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
    legacy["family_records"].pop("architect")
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
        assert current is not None and current.family_records["architect"]["owner_id"] == sys.argv[5]
        try:
            await db_mutations.load_combat_state(sys.argv[3])
        except ValueError as error:
            assert "matching enemy owner" in str(error), error
        else:
            raise AssertionError("Restored an Architect record without its owner")
        legacy = await db_mutations.load_combat_state(sys.argv[4])
        assert legacy is not None and legacy.family_records.get("architect") is None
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
