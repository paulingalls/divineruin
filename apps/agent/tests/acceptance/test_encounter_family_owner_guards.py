# proof-family: combat
"""Family admission through content validation, registered combat entry and snapshot reload."""

import json

import pytest
from acceptance.choir_harness import HOME, ChoirFight
from acceptance.combat_harness_helpers import isolated_content_cache as isolated_content_cache
from acceptance.combat_harness_helpers import mock_combat_agent_factory as mock_combat_agent_factory
from acceptance.defensive_reactions_harness import defense_fight
from acceptance.disruption_reactions_harness import open_stage
from acceptance.encounter_owner_fixtures import alternate_owner_pack as alternate_owner_pack
from acceptance.encounter_owner_fixtures import alternate_owner_seed as alternate_owner_seed
from acceptance.gnasher_harness import GnasherHarness
from acceptance.test_creature_catalog import seed_content
from acceptance.test_still_anchors import declare, enter, strike
from pack_files import pack_file
from sample_fixtures import published_payloads

import choir_scene
import combat_spatial
import db_mutations
import db_queries

pytestmark = [pytest.mark.pack_acceptance, pytest.mark.usefixtures("alternate_owner_pack")]


@pytest.mark.parametrize("solitary", [False, True], ids=["unsupported-named", "solitary-owner"])
async def test_references_refused_at_content_check_and_entry(solitary: bool) -> None:
    rows, read_errors = seed_content.load_tree(pack_file(""))
    assert not read_errors
    template = next(row for row in rows["encounter_templates.json"] if row["id"] == "hollow_architect")
    [owner] = template["enemies"]
    other = {"id": "extra", "creature_id": "bandit", "role": "standard"}
    if solitary:
        owner["role"] = "boss"
        template["enemies"].append(other)
        template["scene_placement"]["actors"]["extra"] = template["scene_placement"]["actors"][owner["id"]]
        diagnostic = "a Named integration is solitary and must have one damage/reward owner"
    else:
        owner["creature_id"] = other["creature_id"]
        diagnostic = f"enemy {owner['id']!r}: unsupported role 'named'"
    diagnostic = f"encounter {template['id']!r}" + (": " if solitary else " ") + diagnostic
    errors, _ = seed_content.validate_rows(rows, check_assets=False)
    assert any(template["id"] in error and diagnostic in error for error in errors)

    fight = GnasherHarness()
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
            assert refusal == diagnostic
            assert not fight.sd.in_combat and fight.sd.combat_state is None
            assert published_payloads(fight.sd.room) == before
            assert await fight.pool.fetchval("SELECT count(*) FROM combat_instances") == count
        finally:
            await fight.pool.execute("UPDATE encounter_templates SET data=$2 WHERE id=$1", template["id"], original)
    finally:
        await fight.close()


@pytest.mark.parametrize("template_only", [False, True], ids=["owner", "template"])
async def test_still_snapshot_requires_record_for_owner_or_template(template_only: bool) -> None:
    fight = GnasherHarness()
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


async def test_other_named_owner_still_offers_objection(rolls) -> None:
    async with defense_fight("mage", ally_archetype="diplomat", encounter="hollow_architect") as fight:
        target, diplomat = fight.players
        state = await fight.reload()
        owner = state.family_records["architect"]["owner_id"]
        spatial = combat_spatial.require_spatial(state)
        origin = combat_spatial.position(spatial, owner)
        combat_spatial.place(state, target, {**origin, "y": origin["y"] + 3})
        await fight.persist()
        await declare(fight, actor_id=owner, **strike(target, action="Geometry Strike"))
        with rolls({}):
            window = await open_stage(fight, "pre_roll")
        assert window["actor_id"] == owner
        assert (diplomat, "diplomat_objection") in {(offer["actor_id"], offer["id"]) for offer in window["reactions"]}


async def test_dormant_choir_scene_refuses_a_different_owner(caplog: pytest.LogCaptureFixture) -> None:
    fight = ChoirFight()
    try:
        await fight.setup(("cleric", "mage"))
        await fight.enter()
        await fight.command("end_combat", {"outcome": "fled"})
        player = fight.players[0]
        row = await db_queries.get_player(player)
        record = choir_scene.read(row, HOME)
        assert record is not None and record["status"] == "dormant"
        record["owner"]["creature_id"] = "bandit"
        record["owner"].pop("family_marks")
        await db_mutations.set_player_flag(player, choir_scene.key(HOME), json.dumps(record))
        await fight.command("enter_location", {"location_id": HOME}, error=True)
        assert "invalid retained Choir HP owner" in caplog.text
    finally:
        await fight.close()
