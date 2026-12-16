import copy
import json
from pathlib import Path

import pytest
from creature_combat_helpers import validate_creature_stat_block
from pack_files import pack_file

from conditions import CONDITION_CATALOG
from creature_schema import validate_creature_stat_block as validate_with_facts
from encounter_actions import ACTION_KINDS
from social_resolution import RESISTANCE_TAGS

# Checks authored exemplars, catalog traits, and the shared shipped-reference corpus.
pytestmark = pytest.mark.pack_acceptance

ROOT = Path(__file__).resolve().parents[3]
CORPUS = ROOT / "packages/shared/fixtures/creature_blocks.json"
CATALOG = pack_file("loot_tables.json")


def test_shared_creature_corpus():
    corpus = json.loads(CORPUS.read_text())
    valid, invalid = corpus["valid"], corpus["invalid"]
    assert set(corpus["action_kinds"]) == set(ACTION_KINDS)
    assert "mark_of_justice" in CONDITION_CATALOG
    assert set(corpus["condition_names"]) == set(CONDITION_CATALOG)
    assert set(corpus["resistance_tags"]) == set(RESISTANCE_TAGS)
    assert len(corpus["condition_names"]) == len(CONDITION_CATALOG)
    assert len(corpus["resistance_tags"]) == len(RESISTANCE_TAGS)
    catalog = json.loads(CATALOG.read_text())
    ids = {row["id"] for row in catalog}
    for case in valid:
        assert case["block"]["loot_table_id"] in ids
        assert validate_creature_stat_block(case["block"]) == [], case["name"]
    for case in invalid:
        if "field" in case:
            assert all(case["field"] in reason for reason in case["expected"]), case["name"]
        assert validate_creature_stat_block(case["block"]) == case["expected"], case["name"]


def test_structured_shared_public_contract_corpus():
    import json
    from pathlib import Path

    from combat_init_validation import validate_enemy_action_shapes
    from encounter_actions import validate_encounter_actions

    root = Path(__file__).resolve().parents[3] / "packages/shared/fixtures"
    corpus = json.loads((root / "creature_blocks.json").read_text())
    for polarity in ("valid", "invalid"):
        cases = [c for c in corpus[polarity] if c["name"].startswith(("structured_save_", "choir_", "still_"))]
        for case in cases:
            enemy = {
                "id": "fixture",
                "action_pool": [*case["block"]["attacks"], *case["block"]["actives"], *case["block"]["reactions"]],
            }
            if polarity == "valid":
                assert validate_creature_stat_block(case["block"]) == []
                validate_enemy_action_shapes([enemy])
                validate_encounter_actions([enemy])
            else:
                assert validate_creature_stat_block(case["block"]) == case["expected"]
                for validate in (validate_enemy_action_shapes, validate_encounter_actions):
                    with pytest.raises(ValueError):
                        validate([enemy])


def test_creature_references_admit_an_alternate_pack():
    block = next(row for row in catalog() if row["id"] == "bandit")
    block.update(home_region="frontier", regions=["frontier"], loot_table_id="loot_frontier")
    assert validate_with_facts(block, loot_ids={"loot_frontier"}, regions_allowed={"frontier"}, family_rules={}) == []


def test_hollow_exemplar_fixtures_match_catalog() -> None:
    exemplar_ids = {"hollow_shadeling", "hollow_hollowmoth"}
    corpus = json.loads(CORPUS.read_text())
    exemplar_names = {"spec_shadeling", "spec_hollowmoth"}
    exemplars = [case for case in corpus["valid"] if case["name"] in exemplar_names]
    assert {case["block"]["id"] for case in exemplars} == exemplar_ids
    catalog = {row["id"]: row for row in json.loads((pack_file("creatures.json")).read_text())}
    for case in exemplars:
        assert case["block"] == catalog[case["block"]["id"]]


def key_paths(node, prefix=()):
    items = node.items() if isinstance(node, dict) else enumerate(node[:1])
    for key, child in items:
        path = (*prefix, key)
        if isinstance(node, dict):
            yield path
        # audio.special keys are free-form, so none of them is required.
        if isinstance(child, (dict, list)) and path != ("audio", "special"):
            yield from key_paths(child, path)


def field_name(path):
    return "".join(f"[{part}]" if type(part) is int else f".{part}" for part in path).lstrip(".")


def test_every_spec_field_is_required():
    corpus = json.loads(CORPUS.read_text())
    for case in corpus["valid"]:
        if not case.get("spec_derived"):
            continue
        for path in key_paths(case["block"]):
            if path[0] in {"damage_affinities", "fly_speed", "tags"}:
                continue
            block = copy.deepcopy(case["block"])
            parent = block
            for part in path[:-1]:
                parent = parent[part]
            del parent[path[-1]]
            name = field_name(path)
            diagnostic = (
                f"{name}: required"
                if path[-1] == "recharge"
                else f"/{'/'.join(map(str, path))}: required property is missing"
            )
            assert validate_creature_stat_block(block) == [diagnostic], case["name"]


@pytest.mark.parametrize("field,value", [("attack_source", "bad"), ("self_heal", "raw_damage")])
def test_catalog_runtime_extensions_use_creature_public_boundary(field, value):
    block = copy.deepcopy(json.loads(CORPUS.read_text())["valid"][0]["block"])
    attack = block["attacks"][0]
    attack.update(attack_source="catalog", self_heal="damage_dealt")
    assert validate_creature_stat_block(block) == []
    attack[field] = value
    assert any(field in problem for problem in validate_creature_stat_block(block))


def catalog():
    return json.loads((pack_file("creatures.json")).read_text())


@pytest.mark.parametrize(
    "sequence",
    [
        None,
        {},
        {"name": "", "attacks": ["Claw"]},
        {"name": "Claw", "attacks": ["Claw"]},
        {"name": "Multiattack", "attacks": []},
        {"name": "Multiattack", "attacks": ["unknown"]},
        {"name": "Multiattack", "attacks": [3]},
    ],
)
def test_python_rejects_invalid_catalog_sequence(sequence):
    row = copy.deepcopy(next(r for r in catalog() if r["id"] == "hollow_mawling"))
    row["multiattack_sequence"] = sequence
    assert validate_creature_stat_block(row)


@pytest.mark.parametrize("change", ["active_only", "ambiguous", "malformed", "name_collision"])
def test_python_rejects_unresolvable_sequence(change):
    row = copy.deepcopy(next(r for r in catalog() if r["id"] == "hollow_mawling"))
    if change == "active_only":
        row["multiattack_sequence"]["attacks"] = [row["actives"][1]["name"]]
    elif change == "ambiguous":
        row["attacks"].append({**row["attacks"][0], "name": "cLAW"})
    elif change == "malformed":
        row["multiattack_sequence"]["attacks"] = "Claw"
    else:
        row["multiattack_sequence"]["name"] = row["actives"][1]["name"]
    assert validate_creature_stat_block(row)


def test_authored_mawling_sequence_validates():
    mawling = next(r for r in catalog() if r["id"] == "hollow_mawling")
    assert validate_creature_stat_block(mawling) == []
    repeated = copy.deepcopy(mawling)
    repeated["multiattack_sequence"]["attacks"] = ["claw", "CLAW"]
    assert validate_creature_stat_block(repeated) == []


@pytest.mark.parametrize(
    "overrides,diagnostic",
    [
        ({"elite": ["claw", "CLAW"], "boss": ["Claw"]}, None),
        ({}, None),
        *[({role: ["Claw"]}, f"/{role}: unknown property") for role in ("bogus", "minion", "standard", "named")],
        *[(value, f": {value!r} is not of type 'object'") for value in (None, [], "elite")],
        *[({"elite": value}, f"/elite: {value!r} is not of type 'array'") for value in (None, "Claw")],
        ({"elite": []}, "/elite: [] should be non-empty"),
        ({"elite": [3]}, "/elite/0: 3 is not of type 'string'"),
        *[({"elite": [ref]}, ".elite: expected unambiguous attack reference") for ref in ("unknown", "Scatter")],
    ],
)
def test_role_sequence_schema(overrides, diagnostic):
    row = copy.deepcopy(next(r for r in catalog() if r["id"] == "hollow_mawling"))
    row["multiattack_sequence"]["attacks_by_role"] = overrides
    if diagnostic is None:
        expected = []
    else:
        path = (
            "multiattack_sequence.attacks_by_role"
            if diagnostic.startswith(".")
            else "/multiattack_sequence/attacks_by_role"
        )
        expected = [path + diagnostic]
    assert validate_creature_stat_block(row) == expected


def test_role_sequence_rejects_ambiguous_reference():
    row = copy.deepcopy(next(r for r in catalog() if r["id"] == "hollow_mawling"))
    row["multiattack_sequence"] = {
        "name": "Multiattack",
        "attacks": ["Dissolution Maw"],
        "attacks_by_role": {"elite": ["claw"]},
    }
    row["attacks"].append({**row["attacks"][0], "name": "cLAW"})
    assert validate_creature_stat_block(row) == [
        "multiattack_sequence.attacks_by_role.elite: expected unambiguous attack reference"
    ]


# Expected traits are independent of the prose-to-content authoring step.
CATALOG_TRAITS = {
    "corrupted_treant": ("bludgeoning piercing", "", "fire"),
    "cave_wyrm": ("acid", "", ""),
    "dire_bear": ("cold", "", ""),
    "war_golem": ("", "poison psychic", ""),
    "deepstone_guardian": ("", "poison psychic", ""),
    "tidecaller_eel": ("", "lightning", ""),
    "thunderbird": ("", "lightning", ""),
    "hollow_shadeling": ("", "poison", "radiant fire"),
    "hollow_hollowmoth": ("", "poison", "fire radiant"),
    "hollow_mawling": ("", "poison", "radiant"),
    "hollow_weaver": ("", "poison", "slashing piercing bludgeoning radiant"),
    "hollow_knight": ("", "poison", "radiant"),
    "hollow_veilrender": ("", "poison", "radiant"),
    "hollow_choir": ("", "acid bludgeoning cold fire lightning necrotic piercing poison slashing", "psychic radiant"),
    "hollow_still": ("", "poison", "radiant fire thunder"),
    "hollow_architect": ("", "poison", "radiant"),
    "hollowed_scout": ("", "poison", "radiant"),
    "hollow_wisp": ("", "poison", "radiant fire"),
    "hollow_warden": ("", "poison", "radiant"),
    "hollow_mawling_young": ("", "poison", "radiant fire"),
}


def test_catalog_damage_traits_and_shared_hollow_floor():
    rows = catalog()
    assert rows
    for row in rows:
        assert validate_creature_stat_block(row) == [], row["id"]
    by_id = {row["id"]: row for row in rows}
    for creature_id, traits in CATALOG_TRAITS.items():
        assert by_id[creature_id]["damage_affinities"] == dict(
            zip(("resistant", "immune", "vulnerable"), (value.split() for value in traits), strict=True)
        ), creature_id
    hollows = [r for r in rows if r["category"] == "hollow"]
    assert hollows
    for row in hollows:
        assert "poison" in row["damage_affinities"]["immune"]
        assert "radiant" in row["damage_affinities"]["vulnerable"]
    treant = next(row for row in rows if row["id"] == "corrupted_treant")
    assert "plant" in treant["tags"]
