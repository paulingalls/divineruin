"""Family admission through content validation, registered combat entry and snapshot reload."""

import json

import pytest
from acceptance.combat_harness_helpers import isolated_content_cache as isolated_content_cache
from acceptance.combat_harness_helpers import mock_combat_agent_factory as mock_combat_agent_factory
from acceptance.encounter_owner_fixtures import alternate_owner_pack as alternate_owner_pack
from acceptance.encounter_owner_fixtures import alternate_owner_seed as alternate_owner_seed
from acceptance.mawling_harness import MawlingHarness
from acceptance.test_creature_catalog import seed_content
from acceptance.test_still_anchors import enter
from pack_files import pack_file
from sample_fixtures import published_payloads

import db_mutations

pytestmark = [pytest.mark.pack_acceptance, pytest.mark.usefixtures("alternate_owner_pack")]


@pytest.mark.parametrize("solitary", [False, True], ids=["unsupported-named", "solitary-owner"])
async def test_references_refused_at_content_check_and_entry(solitary: bool) -> None:
    rows, read_errors = seed_content.load_tree(pack_file(""))
    assert not read_errors
    template = next(row for row in rows["encounter_templates.json"] if row["id"] == "hollow_architect")
    [owner] = template["enemies"]
    other = {"id": "extra", "creature_id": "bandit", "role": "standard"}
    if solitary:
        template["enemies"].append(other)
        template["scene_placement"]["actors"]["extra"] = template["scene_placement"]["actors"][owner["id"]]
        diagnostic = "a Named integration is solitary and must have one damage/reward owner"
    else:
        owner["creature_id"] = other["creature_id"]
        diagnostic = f"enemy {owner['id']!r}: unsupported role 'named'"
    errors, _ = seed_content.validate_rows(rows, check_assets=False)
    assert any(template["id"] in error and diagnostic in error for error in errors)

    fight = MawlingHarness()
    try:
        await fight.prepare((20,), companion=None, location="ashmark_architect_works")
        original = await fight.pool.fetchval("SELECT data FROM encounter_templates WHERE id = $1", template["id"])
        await fight.pool.execute(
            "UPDATE encounter_templates SET data=$2 WHERE id=$1", template["id"], json.dumps(template)
        )
        try:
            before = published_payloads(fight.sd.room)
            count = await fight.pool.fetchval("SELECT count(*) FROM combat_instances")
            refusal = await fight.command("enter_mode", {"mode": "combat", "encounter_id": template["id"]}, error=True)
            assert diagnostic in refusal
            assert not fight.sd.in_combat and fight.sd.combat_state is None
            assert published_payloads(fight.sd.room) == before
            assert await fight.pool.fetchval("SELECT count(*) FROM combat_instances") == count
        finally:
            await fight.pool.execute("UPDATE encounter_templates SET data=$2 WHERE id=$1", template["id"], original)
    finally:
        await fight.close()


@pytest.mark.parametrize("template_only", [False, True], ids=["owner", "template"])
async def test_still_snapshot_requires_record_for_owner_or_template(template_only: bool) -> None:
    fight = MawlingHarness()
    try:
        await fight.prepare((18,), companion=None, location="ashmark_still")
        _, state = await enter(fight)
        snapshot = state.to_dict()
        record = snapshot["family_records"].pop("still")
        owner = next(row for row in snapshot["participants"] if row["id"] == record["owner_id"])
        if template_only:
            owner["creature_id"] = "bandit"
            owner["family_marks"].pop("still")
        else:
            snapshot["encounter_id"] = "unrelated"
        await db_mutations.save_combat_state(state.combat_id, snapshot)
        with pytest.raises(ValueError, match="Still snapshot"):
            await db_mutations.load_combat_state(state.combat_id)
    finally:
        await fight.close()
