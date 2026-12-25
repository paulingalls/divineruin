# proof-family: combat
"""Seeded encounter families are admitted before gameplay starts."""

import asyncio
import importlib
import json
import logging
import sys
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import replace
from pathlib import Path

import asyncpg
import pytest
from acceptance._encounter_registry_helpers import replace_family
from acceptance._wild_shape_harness import ABILITY, DISMISS, FORM, declare, enter, player_declaration, prepare, updates
from acceptance.gnasher_harness import GnasherHarness
from acceptance.test_architect_fight import fight as fight
from acceptance.test_architect_fight import isolated_content_cache as isolated_content_cache
from acceptance.test_architect_fight import mock_combat_agent_factory as mock_combat_agent_factory
from pack_files import pack_file
from sample_fixtures import published_payloads

import ability_registry
import db_mutations
import encounter_registry
import event_types
from ability_registry_catalog import load_ability_modules
from combat_fate_rolls import PacketRolls, PhaseRolls
from combat_participant import CombatParticipant
from combat_state import CombatState
from declarations import Declaration, DeclarationType
from encounter_action_registry import redirect_spell
from encounter_family_content import CreatureRules
from encounter_places import FamilyPlaces
from production_preflight import production_preflight
from session_data import SessionData

pytestmark = pytest.mark.pack_acceptance


@pytest.mark.parametrize(
    "key, location",
    [
        ("architect", "ashmark_architect_works"),
        ("still", "ashmark_still"),
        ("choir", "ashmark_lost_voices"),
    ],
)
async def test_combat_query_reads_registered_facts(reset_db_pool, monkeypatch, key: str, location: str) -> None:
    harness = GnasherHarness()
    try:
        await harness.prepare((20,), companion=None, location=location)
        scene = await harness.command("enter_location", {"location_id": location})
        entry = await harness.command("enter_mode", {"mode": "combat", "encounter_id": scene[key]["encounter_id"]})
        query = {"kind": "combat"}
        expected = {**entry["spatial"], key: entry[key], "oath_choice": None}
        receipt = await harness.command("query_info", query)
        assert receipt == expected
        assert list(receipt) == list(expected)

        registered = next(family for family in encounter_registry.installed_families() if family.key == key)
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
    "family, defect",
    [
        ("architect", "unknown"),
        ("architect", "zero_renamed"),
        ("choir", "zero"),
        ("still", "zero"),
        ("architect", "duplicate"),
        ("architect", "duplicate_template"),
        ("choir", "duplicate"),
        ("choir", "missing_executed_action"),
        ("still", "duplicate"),
    ],
)
async def test_startup_refuses_invalid_family(
    reset_db_pool: str, caplog: pytest.LogCaptureFixture, family: str, defect: str
) -> None:
    connection = await asyncpg.connect(reset_db_pool)
    try:
        owner = await connection.fetchrow("SELECT id, data FROM creatures WHERE data->>'encounter_family' = $1", family)
        assert owner is not None
        identity, original = owner["id"], owner["data"]
        alternate = f"alternate_{family}"
        if defect == "unknown":
            altered = {**json.loads(original), "encounter_family": "unknown_encounter_family"}
            diagnostic = (
                f"{identity}: /encounter_family: unknown encounter_families reference 'unknown_encounter_family'"
            )
        elif defect == "missing_executed_action":
            altered = json.loads(original)
            altered["passives"] = [action for action in altered["passives"] if action["name"] != "No Physical Form"]
            diagnostic = (
                f"encounter family {family!r} owner {identity!r}: executed action 'No Physical Form' is not authored"
            )
        elif defect == "duplicate":
            altered = {**json.loads(original), "id": alternate}
            diagnostic = f"{family!r} requires one owner, found {sorted((identity, alternate))!r}"
        elif defect == "duplicate_template":
            template = "hollow_architect"
            original_template = await connection.fetchval(
                "SELECT data FROM encounter_templates WHERE id = $1", template
            )
            altered = {**json.loads(original_template), "id": alternate}
            diagnostic = f"{family!r} has multiple templates: {sorted((template, alternate))!r}"
        else:
            ordinary = await connection.fetchval("SELECT data FROM creatures WHERE id = 'hollow_shade'")
            altered = {**json.loads(ordinary), "id": alternate if defect == "zero_renamed" else identity}
            diagnostic = f"{family!r} requires one owner, found []"
        try:
            if defect == "duplicate":
                await connection.execute(
                    "INSERT INTO creatures (id, data) VALUES ($1, $2)", alternate, json.dumps(altered)
                )
            elif defect == "duplicate_template":
                await connection.execute(
                    "INSERT INTO encounter_templates (id, data) VALUES ($1, $2)", alternate, json.dumps(altered)
                )
            else:
                await connection.execute(
                    "UPDATE creatures SET id = $2, data = $3 WHERE id = $1",
                    identity,
                    altered["id"],
                    json.dumps(altered),
                )
            with caplog.at_level(logging.INFO, logger="divineruin.preflight"), pytest.raises(SystemExit) as refusal:
                await production_preflight("agent")
            assert refusal.value.code == 1
            assert diagnostic in caplog.text
            assert "preflight complete" not in caplog.text
        finally:
            if defect == "duplicate":
                await connection.execute("DELETE FROM creatures WHERE id = $1", alternate)
            elif defect == "duplicate_template":
                await connection.execute("DELETE FROM encounter_templates WHERE id = $1", alternate)
            else:
                await connection.execute(
                    "UPDATE creatures SET id = $2, data = $3 WHERE id = $1", altered["id"], identity, original
                )
    finally:
        await connection.close()


@pytest.mark.parametrize(
    "defect, value, diagnostic",
    [
        ("type", {}, ": expected CreatureRules"),
        ("container", [("prone", "Source")], ".condition_immunities: expected tuple"),
        ("pair_type", (["prone", "Source"],), ".condition_immunities: expected (condition, source) pair"),
        ("pair_length", (("prone", "Source", "Extra"),), ".condition_immunities: expected (condition, source) pair"),
        ("condition_type", (([], "Source"),), ".condition_immunities: unknown condition []"),
        ("condition_name", (("unknown", "Source"),), ".condition_immunities: unknown condition 'unknown'"),
        ("source_type", (("prone", 1),), ".condition_immunities: expected nonblank source for 'prone'"),
        ("source_blank", (("prone", " "),), ".condition_immunities: expected nonblank source for 'prone'"),
        (
            "duplicate",
            (("prone", "First"), ("prone", "Second")),
            ".condition_immunities: duplicate condition 'prone'",
        ),
        ("missing_before_owner", None, ": required export is missing"),
    ],
)
async def test_startup_refuses_invalid_creature_rules(reset_db_pool, caplog, monkeypatch, defect, value, diagnostic):
    module = json.loads(pack_file("encounter_families.json").read_text())["choir"]
    provider = importlib.import_module(module)
    if defect == "missing_before_owner":
        monkeypatch.delattr(provider, "CREATURE_RULES")
    else:
        monkeypatch.setattr(provider, "CREATURE_RULES", value if defect == "type" else CreatureRules(value))
    conn = await asyncpg.connect(reset_db_pool)
    try:
        original = None
        if defect == "missing_before_owner":
            original = await conn.fetchval("SELECT data FROM creatures WHERE id = 'hollow_choir'")
            assert original is not None
            await conn.execute("UPDATE creatures SET data = data - 'encounter_family' WHERE id = 'hollow_choir'")
        try:
            with caplog.at_level(logging.INFO, logger="divineruin.preflight"), pytest.raises(SystemExit) as refusal:
                await production_preflight("agent")
            assert refusal.value.code == 1
            assert f"encounter family 'choir' module {module!r}: CREATURE_RULES{diagnostic}" in caplog.text
            assert "preflight complete" not in caplog.text
        finally:
            if original is not None:
                await conn.execute("UPDATE creatures SET data = $1 WHERE id = 'hollow_choir'", original)
    finally:
        await conn.close()


async def test_admission_refuses_choir_facts_without_a_place(reset_db_pool, caplog, capsys, monkeypatch):
    module = json.loads(pack_file("encounter_families.json").read_text())["choir"]
    provider = importlib.import_module(module)
    places = provider.PLACES
    monkeypatch.setattr(provider, "PLACES", replace(places, location_facts=replace(places.location_facts, tags=())))
    diagnostic = f"encounter family 'choir' module {module!r}: PLACES.location_facts: requires a place selector"
    with caplog.at_level(logging.INFO, logger="divineruin.preflight"), pytest.raises(SystemExit) as refusal:
        await production_preflight("agent")
    assert refusal.value.code == 1
    assert diagnostic in caplog.text
    assert "preflight complete" not in caplog.text
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[4] / "scripts"))
    assert importlib.import_module("content_check").main() == 1
    assert diagnostic in capsys.readouterr().out


async def test_startup_refuses_places_the_checker_never_saw(reset_db_pool, caplog, monkeypatch):
    provider = importlib.import_module(json.loads(pack_file("encounter_families.json").read_text())["choir"])
    register = provider.register
    monkeypatch.setattr(provider, "register", lambda **deps: replace(register(**deps), places=FamilyPlaces()))
    with pytest.raises(SystemExit):
        await production_preflight("agent")
    assert "encounter family 'choir'" in caplog.text and "must bind the PLACES export" in caplog.text


def write_ability_provider(tmp_path: Path, module: str, source: str) -> None:
    (tmp_path / f"{module}.py").write_text(source)


@pytest.mark.parametrize(
    "claim_id",
    [None, "druid_wild_shape", "primal_wild_shape", "dismiss_wild_shape", "ability_roles_profile_probe_spell"],
)
async def test_startup_refuses_invalid_ability_modules(
    reset_db_pool: str,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    claim_id: str | None,
) -> None:
    connection = await asyncpg.connect(reset_db_pool)
    module = None
    try:
        original = await connection.fetchval("SELECT data FROM ability_modules WHERE id = 'ability_modules'")
        manifest = json.loads(original)
        if claim_id is None:
            manifest["wild_shape"] = "unknown_ability_provider"
            diagnostic = "could not register module 'unknown_ability_provider'"
        else:
            module = f"alternate_{claim_id}"
            if claim_id == "ability_roles_profile_probe_spell":
                source = (
                    "from ability_registry import AbilityRegistration\n"
                    "def register():\n"
                    f"    return AbilityRegistration(key='alternate', spell_ids=({claim_id!r},))\n"
                )
                diagnostic = f"module {module!r} claims spell {claim_id!r} without a spell-profile role"
            else:
                ability_id = claim_id if claim_id == "druid_wild_shape" else "other_ability"
                spell_id = claim_id if claim_id == "primal_wild_shape" else "other_spell"
                dismissal_id = claim_id if claim_id == "dismiss_wild_shape" else "other_dismissal"
                source = (
                    "from dataclasses import replace\n"
                    "from wild_shape_registration import register as original\n"
                    "def register():\n"
                    "    return replace(original(), key='alternate', "
                    f"ability_ids=({ability_id!r},), spell_ids=({spell_id!r},), "
                    f"dismissal_ids=({dismissal_id!r},))\n"
                )
                diagnostic = f"duplicate id {claim_id!r}"
            write_ability_provider(tmp_path, module, source)
            monkeypatch.syspath_prepend(str(tmp_path))
            manifest["alternate"] = module
        try:
            await connection.execute(
                "UPDATE ability_modules SET data = $1 WHERE id = 'ability_modules'", json.dumps(manifest)
            )
            with caplog.at_level(logging.INFO, logger="divineruin.preflight"), pytest.raises(SystemExit) as refusal:
                await production_preflight("agent")
            assert refusal.value.code == 1
            assert diagnostic in caplog.text
            if diagnostic.startswith("duplicate id"):
                assert "'wild_shape'" in caplog.text and "'alternate'" in caplog.text
            assert "preflight complete" not in caplog.text
        finally:
            await connection.execute("UPDATE ability_modules SET data = $1 WHERE id = 'ability_modules'", original)
            await load_ability_modules()
    finally:
        if module is not None:
            sys.modules.pop(module, None)
        await connection.close()


async def test_roleless_registration_leaves_wild_shape_settlement_intact(
    reset_db_pool: str,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    rolls: Callable[[dict[int, int]], AbstractContextManager[None]],
) -> None:
    module = "ability_roles_no_runtime_provider"
    role_key = "roleless_probe"
    write_ability_provider(
        tmp_path,
        module,
        "from ability_registry import AbilityRegistration\n"
        "def register():\n"
        f"    return AbilityRegistration(key={role_key!r})\n",
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    walk = GnasherHarness()
    connection = await asyncpg.connect(reset_db_pool)
    try:
        original = await connection.fetchval("SELECT data FROM ability_modules WHERE id = 'ability_modules'")
        try:
            await connection.execute(
                "UPDATE ability_modules SET data = $1 WHERE id = 'ability_modules'",
                json.dumps({**json.loads(original), role_key: module}),
            )
            await production_preflight("agent")
            registration = next(r for r in ability_registry.installed_registrations() if r.key == role_key)
            assert registration.runtime is None and registration.spell_profile is None

            await walk.prepare((5,), companion=None)
            walk.encounter_id = "bandit_ambush"
            pid = await prepare(walk, "druid", focus=8, stamina=6)
            with rolls({20: 12}):
                await enter(walk)
            await declare(walk, ABILITY, FORM)
            packet = next(p for p in await walk.drain() if p["actor_id"] == pid)
            form = packet["wild_shape"]
            assert form["form_id"] == FORM
            participant = next(p for p in walk.last_result["participants"] if p["id"] == pid)
            assert participant["wild_shape"] == form
            ui_actor = next(p for p in updates(walk)[-1]["combatants"] if p["id"] == pid)
            assert ui_actor["wildShape"]["formId"] == FORM

            shaped_combat = await walk.reload()
            saved = shaped_combat.to_dict()
            actor = next(p for p in saved["participants"] if p["id"] == pid)
            assert actor["ability_states"]["wild_shape"]["form_id"] == FORM
            actor["ability_states"] = {**actor["ability_states"], role_key: {}}
            await db_mutations.save_combat_state(shaped_combat.combat_id, saved)
            try:
                with pytest.raises(ValueError, match=f"{pid}: unregistered participant ability state '{role_key}'"):
                    await db_mutations.load_combat_state(shaped_combat.combat_id)
            finally:
                await db_mutations.save_combat_state(shaped_combat.combat_id, shaped_combat.to_dict())

            await player_declaration(walk, {"kind": "interact", "actor_id": pid, "action": DISMISS})
            result = await walk.command("resolve_phase", {})
            packet = next(p for p in result["packets"] if p["actor_id"] == pid)
            dismissed = {"actor_id": pid, "form_id": FORM, "reason": "dismissed"}
            assert packet["wild_shape_ended"] == updates(walk)[-1]["wild_shape_ended"] == [dismissed]
            await walk.drain()

            await declare(walk, ABILITY, FORM)
            await walk.drain()
            ended = await walk.command("end_combat", {"outcome": "fled"})
            event = next(e for e in published_payloads(walk.sd.room) if e["type"] == event_types.COMBAT_ENDED)
            reverted = {"actor_id": pid, "form_id": FORM, "reason": "combat_ended"}
            assert ended["wild_shape_ended"] == event["wild_shape_ended"] == [reverted]
            assert await db_mutations.load_combat_state(shaped_combat.combat_id) is None
        finally:
            try:
                await walk.close()
            finally:
                await connection.execute("UPDATE ability_modules SET data = $1 WHERE id = 'ability_modules'", original)
                await load_ability_modules()
    finally:
        sys.modules.pop(module, None)
        await connection.close()


async def test_startup_refuses_two_spell_projection_providers(reset_db_pool, caplog, monkeypatch):
    architect, choir = (
        next(family for family in encounter_registry.installed_families() if family.key == key)
        for key in ("architect", "choir")
    )
    duplicate = replace(choir, actions=replace(choir.actions, spell_projection=architect.actions.spell_projection))
    module = json.loads(pack_file("encounter_families.json").read_text())["choir"]
    monkeypatch.setattr(importlib.import_module(module), "register", lambda **kwargs: duplicate)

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

    families = sorted(
        (family for family in encounter_registry.installed_families() if family.key in {"architect", "choir"}),
        key=lambda family: family.actions.priority,
    )
    for family, hook in zip(families, (first, second), strict=True):
        replace_family(monkeypatch, family.key, actions=replace(family.actions, spell_redirect=hook))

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
