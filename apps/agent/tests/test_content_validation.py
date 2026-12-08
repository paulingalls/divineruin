import json
from pathlib import Path

import pytest
from sample_fixtures import catalog_encounters

from creature_tiers import tier_for_player_level
from world_effect_targets import is_valid_disposition_target

CONTENT_DIR = Path(__file__).parent.parent.parent.parent / "content"


def _load_json(filename: str) -> list[dict]:
    path = CONTENT_DIR / filename
    if not path.exists():
        pytest.skip(f"{filename} not found")
    return catalog_encounters() if filename == "encounter_templates.json" else json.loads(path.read_text())


def _load_ids(filename: str, id_field: str = "id") -> set[str]:
    return {entity[id_field] for entity in _load_json(filename)}


class TestContentCrossReferences:
    def test_the_shared_validator_rejects_an_unknown_disposition_target(self):
        """Unknown positive inputs must be refused rather than accepted by a default branch."""
        npc_ids, companion_ids = _load_ids("npcs.json"), _load_ids("companions.json")
        assert not is_valid_disposition_target("guildmaster_toren", npc_ids, companion_ids)
        assert is_valid_disposition_target("companion", npc_ids, companion_ids)
        assert not is_valid_disposition_target("companion", npc_ids, set())

    def test_companions_are_not_npcs_json_rows(self):
        npc_ids, companion_ids = _load_ids("npcs.json"), _load_ids("companions.json")
        assert companion_ids
        assert not (companion_ids & npc_ids)
        assert "companion_kael" in companion_ids

    def test_every_location_is_reachable(self):
        locations = json.loads((CONTENT_DIR / "locations.json").read_text())
        assert locations, "Location catalog is empty"
        exits = {
            loc["id"]: {
                direction: info["destination"] if isinstance(info, dict) else info
                for direction, info in loc.get("exits", {}).items()
            }
            for loc in locations
        }
        root = "accord_market_square"
        assert root in exits, f"Missing starting location '{root}'"

        visited = set()
        pending = [root]
        while pending:
            source = pending.pop()
            if source not in visited:
                visited.add(source)
                pending.extend(exits[source].values())
        assert visited == exits.keys(), f"Unreachable locations: {sorted(exits.keys() - visited)}"


class TestContentIntegrity:
    def test_enemy_resistance_tags_are_canonical(self):
        from social_resolution import RESISTANCE_TAGS

        for enc in _load_json("encounter_templates.json"):
            for enemy in enc.get("enemies", []):
                for tag in enemy.get("resistance_tags", []):
                    assert tag in RESISTANCE_TAGS, (
                        f"Encounter '{enc['id']}' enemy '{enemy.get('id')}' has unknown "
                        f"resistance_tag '{tag}' (expected one of {RESISTANCE_TAGS})"
                    )

    def test_items_have_required_fields(self):
        items = _load_json("items.json")
        for item in items:
            assert "id" in item, f"Item missing 'id': {item.get('name', '?')}"
            assert "name" in item, f"Item '{item['id']}' missing 'name'"
            assert "type" in item, f"Item '{item['id']}' missing 'type'"

    def test_hollow_patrol_greyvale_exists(self):
        encounter_ids = _load_ids("encounter_templates.json")
        assert "hollow_patrol_greyvale" in encounter_ids

    def test_ruins_guardian_exists(self):
        encounter_ids = _load_ids("encounter_templates.json")
        assert "ruins_guardian" in encounter_ids

    def test_required_items_exist(self):
        item_ids = _load_ids("items.json")
        required = [
            "ruins_journal_fragment",
            "guild_contract_greyvale",
            "healing_potion",
            "hollow_ward_charm",
            "millhaven_provisions",
        ]
        for item_id in required:
            assert item_id in item_ids, f"Required item '{item_id}' not found"

    def test_required_npcs_exist(self):
        npc_ids = _load_ids("npcs.json")
        required = ["wounded_rider", "innkeeper_maren", "faction_investigator_valdris"]
        for npc_id in required:
            assert npc_id in npc_ids, f"Required NPC '{npc_id}' not found"

    def test_greyvale_quest_has_8_stages(self):
        quests = _load_json("quests.json")
        greyvale = next((q for q in quests if q["id"] == "greyvale_anomaly"), None)
        assert greyvale is not None, "greyvale_anomaly quest not found"
        assert len(greyvale["stages"]) == 8, f"Expected 8 stages, got {len(greyvale['stages'])}"


_ENEMY_REQUIRED_FIELDS = (
    "id",
    "name",
    "level",
    "ac",
    "hp",
    "attributes",
    "action_pool",
    "xp_value",
    "catalog_audio",
)
_ATTRIBUTE_KEYS = ("strength", "dexterity", "constitution", "intelligence", "wisdom", "charisma")
_NEW_ENCOUNTER_ENEMY_COUNTS = {
    "bandit_ambush": 5,  # 4 Bandits + 1 Bandit Captain
    "ashmark_patrol": 3,
    "cult_cell": 4,
    "hollow_corrupted_settlement": 4,
}


class TestM62HostileEncounters:
    def _encounters(self) -> dict[str, dict]:
        return {e["id"]: e for e in _load_json("encounter_templates.json")}

    def _factions(self) -> dict[str, dict]:
        return {f["id"]: f for f in _load_json("factions.json")}

    def test_four_new_encounters_exist_with_expected_enemy_counts(self):
        encs = self._encounters()
        for eid, count in _NEW_ENCOUNTER_ENEMY_COUNTS.items():
            assert eid in encs, f"missing encounter '{eid}'"
            assert len(encs[eid]["enemies"]) == count, (
                f"encounter '{eid}' expected {count} enemies, got {len(encs[eid]['enemies'])}"
            )

    def test_new_encounter_enemies_have_full_stat_blocks(self):
        encs = self._encounters()
        for eid in _NEW_ENCOUNTER_ENEMY_COUNTS:
            for enemy in encs[eid]["enemies"]:
                for field in _ENEMY_REQUIRED_FIELDS:
                    assert field in enemy, f"'{eid}' enemy '{enemy.get('id', '?')}' missing '{field}'"
                for attr in _ATTRIBUTE_KEYS:
                    assert attr in enemy["attributes"], f"'{eid}' enemy '{enemy['id']}' attributes missing '{attr}'"
                assert len(enemy["action_pool"]) > 0, f"'{eid}' enemy '{enemy['id']}' has no actions"

    def test_thornwatch_faction_exists_with_reputation_tiers(self):
        factions = self._factions()
        assert "thornwatch" in factions, "thornwatch faction not found in factions.json"
        tiers = factions["thornwatch"]["reputation_tiers"]
        assert "friendly" in tiers, "thornwatch reputation_tiers missing 'friendly'"
        assert "threshold" in tiers["friendly"]

    def test_ashmark_patrol_stance_gate_references_real_faction_and_tier(self):
        gate = self._encounters()["ashmark_patrol"]["stance_gate"]
        factions = self._factions()
        assert gate["faction"] in factions, f"stance_gate faction '{gate['faction']}' not in factions.json"
        tiers = factions[gate["faction"]]["reputation_tiers"]
        assert gate["allied_at_or_above"] in tiers, (
            f"stance_gate tier '{gate['allied_at_or_above']}' not in {gate['faction']} reputation_tiers"
        )

    def test_ashmark_stance_resolves_allied_high_hostile_low(self):
        from encounter_stance import resolve_encounter_stance

        gate = self._encounters()["ashmark_patrol"]["stance_gate"]
        tiers = self._factions()[gate["faction"]]["reputation_tiers"]
        assert resolve_encounter_stance(gate, 25, tiers) == "allied"
        assert resolve_encounter_stance(gate, -10, tiers) == "hostile"


class TestLootAndCurrencyContent:
    def test_every_enemy_authors_expected_tier(self):
        path = CONTENT_DIR / "encounter_templates.json"
        assert path.is_file(), f"missing encounter corpus: {path}"
        encounters = catalog_encounters()
        assert encounters
        rows = [(enc["id"], enemy) for enc in encounters for enemy in enc.get("enemies", [])]
        assert len(rows) == 42
        named = {
            "Shadeling": 1,
            "Mawling": 2,
            "Hollowed Knight": 3,
            "Cult Fanatic": 1,
            "The Choir": 4,
            "The Architect": 4,
        }
        carriers = {name: 0 for name in named}
        for enc_id, enemy in rows:
            label = f"encounter '{enc_id}' enemy '{enemy['id']}'"
            tier = enemy.get("tier")
            assert type(tier) is int and 1 <= tier <= 4, f"{label} invalid tier {tier!r}"
            expected = named.get(enemy["name"], tier_for_player_level(enemy["level"]))
            if enemy["name"] in carriers:
                carriers[enemy["name"]] += 1
            assert tier == expected, f"{label} tier {tier} != {expected}"
        assert all(carriers.values()), carriers

    def test_material_sell_value_below_craft_value(self):
        materials = [i for i in _load_json("items.json") if "craft_value" in i]
        assert materials, "expected at least one material item carrying a craft_value"
        for mat in materials:
            assert mat["value_base"] < mat["craft_value"], (
                f"Material '{mat['id']}' sell value_base {mat['value_base']} is not < "
                f"craft_value {mat['craft_value']} (D78)"
            )


_HOSTILE_CONDITIONS = frozenset({"charmed", "frightened", "poisoned", "prone", "paralyzed"})


class TestEnemyHostileConditionContent:
    def _enemy_actions_with_condition(self):
        for enc in _load_json("encounter_templates.json"):
            for enemy in enc.get("enemies", []):
                for action in enemy.get("action_pool", []):
                    if action.get("applies_condition") is not None:
                        yield enc["id"], enemy, action

    def test_enemy_applies_condition_is_catalog_key_with_valid_save_and_dc(self):
        import check_resolution_save
        import conditions

        for enc_id, enemy, action in self._enemy_actions_with_condition():
            cond = action["applies_condition"]
            assert cond in conditions.CONDITION_CATALOG, (
                f"'{enc_id}' enemy '{enemy['id']}' action '{action['name']}' "
                f"applies_condition '{cond}' is not a known condition"
            )
            # Use the SAME save-key check the load gate + runtime resolver use (accepts a full name
            # OR a 3-letter abbrev), so this fast-lane test can't be stricter than what the engine runs.
            assert check_resolution_save.is_valid_save_key(action.get("save")), (
                f"'{enc_id}' enemy '{enemy['id']}' action '{action['name']}' save '{action.get('save')}' "
                f"is not a valid save key"
            )
            assert isinstance(action.get("dc"), int), (
                f"'{enc_id}' enemy '{enemy['id']}' action '{action['name']}' dc must be an int"
            )

    def test_at_least_one_enemy_action_inflicts_a_hostile_condition(self):
        conditions_seen = {action["applies_condition"] for _, _, action in self._enemy_actions_with_condition()}
        assert conditions_seen & _HOSTILE_CONDITIONS, (
            "expected at least one enemy action_pool entry to declare a hostile "
            f"applies_condition ({sorted(_HOSTILE_CONDITIONS)}), found none"
        )


def test_quest_stages_use_scene_hints():
    quests = json.loads((CONTENT_DIR / "quests.json").read_text())
    assert quests and all(quest["stages"] for quest in quests)
    for quest in quests:
        for stage in quest["stages"]:
            assert "hints" not in stage, (quest["id"], stage["id"])


def test_every_quest_projects_for_a_refused_player():
    from quest_world_effects import project_quest_without_companion

    for quest in _load_json("quests.json"):
        project_quest_without_companion(quest)
