"""Encounter templates have no strict loader, so malformed conditions must fail at combat start."""

import json
import re
from pathlib import Path

import pytest
from pack_files import pack_file

from combat_init import validate_enemy_action_shapes, validate_enemy_resistance_tags
from condition_catalog import CONDITION_CATALOG
from encounter_actions import validate_encounter_actions

FIXTURE_PATH = Path(__file__).resolve().parents[4] / "packages" / "shared" / "fixtures" / "enemy_action_shapes.json"
ACTION_SHAPES = json.loads(FIXTURE_PATH.read_text())


class TestValidateEnemyActionConditions:
    def test_unknown_condition_raises(self):
        case = next(row for row in CONTRACT_CORPUS["invalid"] if row["name"] == "unknown_condition")
        with pytest.raises(ValueError) as error:
            validate_enemy_action_shapes([{"id": "fixture", "action_pool": case["block"]["attacks"]}])
        assert (
            str(error.value)
            == "enemy 'fixture' action 'Corrosive Touch' applies_condition 'sleepy' is not a known condition"
        )

    def test_missing_save_raises_at_load(self):
        # The resolver hard-reads action["save"]; a missing save must fail loud HERE (combat start),
        # not as a mid-fight KeyError deep in the phase loop.
        enemies = [
            {
                "id": "hollow_rend_1",
                "action_pool": [{"name": "Hollow Shriek", "applies_condition": "frightened", "dc": 12}],
            }
        ]
        with pytest.raises(ValueError, match="save"):
            validate_enemy_action_shapes(enemies)

    def test_missing_or_nonint_dc_raises_at_load(self):
        enemies = [
            {
                "id": "hollow_rend_1",
                "action_pool": [{"name": "Hollow Shriek", "applies_condition": "frightened", "save": "wisdom"}],
            }
        ]
        with pytest.raises(ValueError, match="dc"):
            validate_enemy_action_shapes(enemies)

    def test_invalid_save_attribute_raises_at_load(self):
        enemies = [
            {
                "id": "hollow_rend_1",
                "action_pool": [{"name": "Hollow Shriek", "applies_condition": "frightened", "save": "luck", "dc": 12}],
            }
        ]
        with pytest.raises(ValueError, match="save"):
            validate_enemy_action_shapes(enemies)

    def test_abbreviated_save_key_is_accepted(self):
        # The resolver expands "wis" -> "wisdom" (roll_participant_save), so the load-gate must
        # accept the same abbreviated form — else content the engine could run fails loud at start.
        enemies = [
            {
                "id": "hollow_rend_1",
                "action_pool": [{"name": "Hollow Shriek", "applies_condition": "frightened", "save": "wis", "dc": 12}],
            }
        ]
        validate_enemy_action_shapes(enemies)  # no raise

    @pytest.mark.parametrize("fixture_name", ["valid_combined_bite", "valid_half_on_success", "corruption_wave"])
    def test_supported_damage_and_save_shapes_are_accepted(self, fixture_name):
        enemies = [{"id": "fixture_enemy", "action_pool": [ACTION_SHAPES[fixture_name]]}]
        validate_enemy_action_shapes(enemies)

    def test_half_on_success_without_save_is_refused(self):
        enemies = [{"id": "fixture_enemy", "action_pool": [ACTION_SHAPES["invalid_half_without_save"]]}]
        with pytest.raises(ValueError) as error:
            validate_enemy_action_shapes(enemies)
        assert (
            str(error.value)
            == "enemy 'fixture_enemy' action 'Malformed Wave' condition/save damage needs a valid 'save' attribute, got None"
        )

    def test_half_on_success_without_damage_is_refused(self):
        # half_on_success halves action["damage"]; a "0"-damage row would resolve as a save that
        # deals nothing, so the load gate refuses it. The row carries a valid save/dc, so only the
        # damage check can raise here.
        enemies = [{"id": "fixture_enemy", "action_pool": [ACTION_SHAPES["invalid_half_without_damage"]]}]
        with pytest.raises(ValueError) as error:
            validate_enemy_action_shapes(enemies)
        assert str(error.value) == "enemy 'fixture_enemy' action 'Hollow Wave' half_on_success needs non-zero 'damage'"

    def test_zero_damage_condition_action_does_not_raise(self):
        enemies = [
            {
                "id": "hollow_rend_1",
                "action_pool": [
                    {
                        "name": "Hollow Shriek",
                        "applies_condition": "frightened",
                        "save": "wisdom",
                        "dc": 12,
                        "damage": "0",
                    }
                ],
            }
        ]
        validate_enemy_action_shapes(enemies)  # no raise

    def test_action_with_no_applies_condition_does_not_raise(self):
        enemies = [
            {
                "id": "bandit_1",
                "action_pool": [
                    {"name": "Short Sword", "damage": "1d6+2"},
                ],
            }
        ]
        validate_enemy_action_shapes(enemies)  # no raise


class TestValidateEnemyResistanceTags:
    """Unknown resistance tags otherwise silently bypass the argument DC modifier."""

    def test_known_tags_do_not_raise(self):
        enemies = [{"id": "mawling_1", "resistance_tags": ["pragmatic", "suspicious"]}]
        validate_enemy_resistance_tags(enemies)  # no raise

    def test_missing_field_does_not_raise(self):
        # resistance_tags is optional — an enemy without it is un-de-escalatable, not an error.
        validate_enemy_resistance_tags([{"id": "goblin", "action_pool": []}])  # no raise

    def test_unknown_tag_raises(self):
        enemies = [{"id": "mawling_1", "resistance_tags": ["pragmatic", "grumpy"]}]
        with pytest.raises(ValueError, match="grumpy"):
            validate_enemy_resistance_tags(enemies)

    def test_non_list_tags_raises(self):
        enemies = [{"id": "mawling_1", "resistance_tags": "pragmatic"}]
        with pytest.raises(ValueError, match="resistance_tags"):
            validate_enemy_resistance_tags(enemies)


@pytest.mark.asyncio
@pytest.mark.parametrize("defect", [None, "dc", "resistance_tags", "unknown kind"])
async def test_combat_entry_calls_public_shape_and_resistance_guards(monkeypatch, defect):
    import copy
    from unittest.mock import Mock

    from livekit.agents.llm import ToolError
    from sample_fixtures import make_context

    import combat_init
    import combat_init_participants
    import combat_init_validation
    import creature_schema
    from tests.combat.test_start_combat import SAMPLE_ENCOUNTER, _make_start_combat_mocks

    assert creature_schema.validate_enemy_action_shapes is combat_init_validation.validate_enemy_action_shapes
    assert creature_schema.validate_enemy_resistance_tags is combat_init_validation.validate_enemy_resistance_tags
    shapes = Mock(wraps=combat_init_validation.validate_enemy_action_shapes)
    resistance = Mock(wraps=combat_init_validation.validate_enemy_resistance_tags)
    monkeypatch.setattr(combat_init_participants, "validate_enemy_action_shapes", shapes)
    monkeypatch.setattr(combat_init_participants, "validate_enemy_resistance_tags", resistance)
    mutations, queries, content = _make_start_combat_mocks()
    encounter = copy.deepcopy(SAMPLE_ENCOUNTER)
    from sample_fixtures import load_test_creature

    enemy = await load_test_creature(
        "fixture_goblin", encounter_id="fixture", enemy_id=encounter["enemies"][0]["id"], role="standard"
    )
    enemy["action_pool"][0].update(applies_condition="blinded", save="dexterity", dc=12)
    enemy["resistance_tags"] = ["pragmatic"]
    if defect == "dc":
        enemy["action_pool"][0]["dc"] = "12"
    elif defect == "resistance_tags":
        enemy["resistance_tags"] = ["unknown"]
    elif defect == "unknown kind":
        enemy["action_pool"] = [{"name": "Decree", "kind": "decree"}]
    content.get_encounter_template.return_value = encounter

    async def load(creature_id, **kwargs):
        return enemy

    content.load_creature_enemy = load
    if defect:
        with pytest.raises(ToolError, match=defect):
            await combat_init._start_combat_impl(
                make_context(),
                "fixture",
                "Fixture",
                mutations=mutations,
                queries=queries,
                relationship_queries=queries,
                content=content,
            )
        mutations.save_combat_state.assert_not_called()
    else:
        await combat_init._start_combat_impl(
            make_context(),
            "fixture",
            "Fixture",
            mutations=mutations,
            queries=queries,
            relationship_queries=queries,
            content=content,
        )
        resistance.assert_called_once_with([enemy])
        mutations.save_combat_state.assert_called_once()
    shapes.assert_called_once_with([enemy])


CONTRACT_CORPUS = json.loads((FIXTURE_PATH.parent / "creature_blocks.json").read_text())


@pytest.mark.parametrize("name", sorted(CONDITION_CATALOG))
def test_all_installed_conditions_are_admitted_as_applies_condition(name):
    action = {"name": name, "applies_condition": name, "save": "wisdom", "dc": 12}
    validate_enemy_action_shapes([{"id": "fixture", "action_pool": [action]}])


def test_authored_precise_strike_is_admitted_as_encounter_action():
    rows = json.loads(pack_file("archetype_abilities.json").read_text())
    action = next(row for row in rows if row["id"] == "rogue_precise_strike")
    assert action["applies_condition"] == "precise_strike"
    validate_enemy_action_shapes([{"id": "fixture", "action_pool": [{**action, "save": "dex", "dc": 10}]}])


@pytest.mark.parametrize(
    "case",
    [r for r in CONTRACT_CORPUS["valid"] if r["name"].startswith(("recharge_", "advantage_", "active_"))],
    ids=lambda r: r["name"],
)
def test_structured_recharge_action_advantage_active_contract(case):
    block = case["block"]
    actions = block["actives"] or block["attacks"]
    enemy = {"id": "fixture", "action_pool": actions}
    validate_enemy_action_shapes([enemy])
    validate_encounter_actions([enemy])


@pytest.mark.parametrize(
    "case",
    [
        r
        for r in CONTRACT_CORPUS["invalid"]
        if r["name"].startswith(("recharge_", "advantage_", "active_healing_", "active_prepare_attack_", "mark_"))
        or (r["name"].startswith("active_attack_") and "_type_" in r["name"])
    ],
    ids=lambda r: r["name"],
)
def test_structured_recharge_action_advantage_active_contract_rejection(case):
    block = case["block"]
    actions = block["actives"] or block["attacks"]
    enemy = {"id": "fixture", "action_pool": actions}
    expected = re.sub(r"(attacks|actives|reactions)\[\d+\]", "fixture", case["expected"][0])
    with pytest.raises(ValueError) as error:
        validate_encounter_actions([enemy])
    assert str(error.value) == expected


@pytest.mark.parametrize("expression", ["1d8", "2d6+0", "3d4+2"])
def test_active_contract_healing_uses_real_dice(expression):
    import random

    import dice
    from encounter_actions import validate_encounter_actions

    validate_encounter_actions(
        [
            {
                "id": "captain",
                "action_pool": [
                    {"kind": "healing", "reach": 30, "target_group": "allied_bandits", "healing": expression},
                ],
            }
        ]
    )
    assert dice.roll(expression, rng=random.Random(0)).total > 0
