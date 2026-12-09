import copy
import json
import re
from pathlib import Path

import pytest
from pack_files import pack_file

from _gods_content import admit_gods, archetype_ids, engine_implementations, load_gods

ROOT = Path(__file__).resolve().parents[3]
CORPUS = json.loads((ROOT / "packages/shared/fixtures/god_profiles.json").read_text())
CATALOG = json.loads((pack_file("gods.json")).read_text())
TIERS = {"acknowledged", "devoted", "exalted"}
EXPECTED_MODIFIERS = {
    "veythar": [("flickering_damage_dice", "arcane_flickering", 2)],
    "kaelen": [("generation_delta", "combat_aid", -1)],
    "aelora": [("ward_penalty_immunity", "inside_active_veil_ward", True)],
    "thyra": [("primal_multiplier_steps", "primal_on_natural_ground", -1), ("generation_delta", "natural_ground", -1)],
    "syrath": [("generation_delta", "hidden_or_stealthed", -2)],
    "orenthel": [("generation_override", "healing", 0)],
    "valdris": [("generation_multiplier", "wrongdoer_target", 0.5)],
    "mortaen": [("generation_override", "target_at_zero_hp", 0)],
    "nythera": [("generation_delta", "unvisited_location", -1)],
    "zhael": [("echo_roll_choice", "overreach", 2)],
}


def test_valdris_paladin_oath_clause():
    valdris = next(row for row in load_gods() if row["god_id"] == "valdris")
    assert valdris["layer_4_synergy_matrix"]["paladin"] == CORPUS["oath_of_justice"]


def test_zhael_paladin_timed_oath_clause():
    zhael = next(row for row in load_gods() if row["god_id"] == "zhael")
    assert zhael["layer_4_synergy_matrix"]["paladin"] == CORPUS["promised_hour"]


def test_authored_layers_match_mechanics():
    rows = load_gods()
    assert len(rows) == len(CORPUS["patron_ids"]) == 10
    for patron_id, gift_id in (
        ("mortaen", "mortaen_deaths_awareness"),
        ("nythera", "nythera_horizon_sense"),
        ("orenthel", "orenthel_dawns_resilience"),
    ):
        gift = next(row["layer_1_gift"] for row in rows if row["god_id"] == patron_id)
        assert (gift["id"], gift["status"], gift["resolution"], gift["implementation_id"]) == (
            gift_id,
            "active",
            "engine",
            gift_id,
        )
    doc = (ROOT / "docs/game_mechanics/game_mechanics_patrons.md").read_text()
    sections = {}
    for section in doc.split("### ")[1:]:
        patron = section.split(",", 1)[0].lower()
        if patron in CORPUS["patron_ids"]:
            sections[patron] = dict(
                (tier.lower(), name.strip())
                for tier, name in re.findall(r"^\| (Acknowledged|Devoted|Exalted) \| ([^|]+) \|", section, re.M)
            )
    assert len(sections) == 10
    assert sum(len(tiers) for tiers in sections.values()) == 30
    narrated = {
        "veythar_lorekeepers_library",
        "valdris_discern_lies",
        "syrath_whisper_network",
        "nythera_charted_course",
        "mortaen_speak_with_dead",
        "zhael_prophecy_fragment",
        "syrath_the_veilwatchers_eye",
    }
    abilities = [a for row in rows for a in row["layer_3_tier_abilities"].values()]
    assert len(abilities) == len({a["id"] for a in abilities}) == 30
    assert {a["id"] for a in abilities if (a["status"], a["resolution"]) == ("active", "narrated")} == narrated
    passives = {"veythar_scholars_ward", "kaelen_warriors_endurance", "orenthel_beacon", "nythera_tidewalker"}
    battle_cry = "kaelen_battle_cry_of_the_ironhand"
    judgment = "kaelen_kaelens_judgment"
    surge = "orenthel_restoration_surge"
    devoted = next(row["layer_3_tier_abilities"]["devoted"] for row in rows if row["god_id"] == "orenthel")
    assert tuple(devoted[key] for key in ("id", "status", "resolution", "implementation_id", "recharge")) == (
        surge,
        "active",
        "engine",
        surge,
        "long_rest",
    )
    shield = "aelora_community_shield"
    aelora = next(row["layer_3_tier_abilities"]["devoted"] for row in rows if row["god_id"] == "aelora")
    assert tuple(aelora.get(key) for key in ("id", "status", "resolution", "implementation_id", "recharge")) == (
        shield,
        "active",
        "engine",
        shield,
        "long_rest",
    )
    mark = "valdris_mark_of_justice"
    valdris = next(row["layer_3_tier_abilities"]["devoted"] for row in rows if row["god_id"] == "valdris")
    assert (
        valdris["id"],
        valdris["status"],
        valdris["resolution"],
        valdris.get("implementation_id"),
        valdris["recharge"],
    ) == (mark, "active", "engine", mark, "long_rest")
    veilstep_id = "syrath_veilstep"
    veilstep = next(row["layer_3_tier_abilities"]["devoted"] for row in rows if row["god_id"] == "syrath")
    assert (
        veilstep["id"],
        veilstep["status"],
        veilstep["resolution"],
        veilstep.get("implementation_id"),
        veilstep["recharge"],
    ) == (veilstep_id, "active", "engine", veilstep_id, "long_rest")
    gateway_id = "nythera_beyond_the_horizon"
    gateway = next(row["layer_3_tier_abilities"]["exalted"] for row in rows if row["god_id"] == "nythera")
    assert (
        gateway["id"],
        gateway["status"],
        gateway["resolution"],
        gateway.get("implementation_id"),
        gateway["recharge"],
    ) == (gateway_id, "active", "engine", gateway_id, "per_session")
    walk_id = "mortaen_threshold_walk"
    walk = next(row["layer_3_tier_abilities"]["exalted"] for row in rows if row["god_id"] == "mortaen")
    assert tuple(walk.get(key) for key in ("id", "status", "resolution", "implementation_id", "recharge")) == (
        walk_id,
        "active",
        "engine",
        walk_id,
        "per_session",
    )
    thornwall_id = "thyra_thornwall"
    thornwall = next(row["layer_3_tier_abilities"]["devoted"] for row in rows if row["god_id"] == "thyra")
    assert tuple(thornwall.get(key) for key in ("id", "status", "resolution", "implementation_id", "recharge")) == (
        thornwall_id,
        "active",
        "engine",
        thornwall_id,
        "long_rest",
    )
    wrath_id = "thyra_wildmothers_wrath"
    wrath = next(row["layer_3_tier_abilities"]["exalted"] for row in rows if row["god_id"] == "thyra")
    assert tuple(wrath.get(key) for key in ("id", "status", "resolution", "implementation_id", "recharge")) == (
        wrath_id,
        "active",
        "engine",
        wrath_id,
        "per_session",
    )
    verdict_id = "valdris_the_scales_verdict"
    verdict = next(row["layer_3_tier_abilities"]["exalted"] for row in rows if row["god_id"] == "valdris")
    assert tuple(verdict.get(key) for key in ("id", "status", "resolution", "implementation_id", "recharge")) == (
        verdict_id,
        "active",
        "engine",
        verdict_id,
        "per_session",
    )
    unravel_id = "zhael_unravel_fate"
    unravel = next(row["layer_3_tier_abilities"]["exalted"] for row in rows if row["god_id"] == "zhael")
    assert tuple(unravel.get(key) for key in ("id", "status", "resolution", "implementation_id", "recharge")) == (
        unravel_id,
        "active",
        "engine",
        unravel_id,
        "per_session",
    )
    ward_id = "mortaen_death_ward"
    ward = next(row["layer_3_tier_abilities"]["acknowledged"] for row in rows if row["god_id"] == "mortaen")
    assert tuple(ward.get(key) for key in ("id", "status", "resolution", "implementation_id", "recharge")) == (
        ward_id,
        "active",
        "engine",
        ward_id,
        "long_rest",
    )
    embrace_id = "orenthel_dawns_embrace"
    embrace = next(row["layer_3_tier_abilities"]["exalted"] for row in rows if row["god_id"] == "orenthel")
    assert tuple(embrace.get(key) for key in ("id", "status", "resolution", "implementation_id", "recharge")) == (
        embrace_id,
        "active",
        "engine",
        embrace_id,
        "per_session",
    )
    echo_id = "veythar_wellspring_echo"
    echo = next(row["layer_3_tier_abilities"]["exalted"] for row in rows if row["god_id"] == "veythar")
    assert tuple(echo.get(key) for key in ("id", "status", "resolution", "implementation_id", "recharge")) == (
        echo_id,
        "active",
        "engine",
        echo_id,
        "per_session",
    )
    blessing_id = "aelora_craft_blessing"
    blessing = next(row["layer_3_tier_abilities"]["acknowledged"] for row in rows if row["god_id"] == "aelora")
    assert tuple(blessing.get(key) for key in ("id", "status", "resolution", "implementation_id", "recharge")) == (
        blessing_id,
        "active",
        "engine",
        blessing_id,
        "always",
    )
    season_id = "thyra_seasonal_attunement"
    season = next(row["layer_3_tier_abilities"]["acknowledged"] for row in rows if row["god_id"] == "thyra")
    assert tuple(season.get(key) for key in ("id", "status", "resolution", "implementation_id", "recharge")) == (
        season_id,
        "active",
        "engine",
        season_id,
        "always",
    )
    passives.add(season_id)
    hearthfire_id = "aelora_hearthfire"
    hearthfire = next(row["layer_3_tier_abilities"]["exalted"] for row in rows if row["god_id"] == "aelora")
    assert tuple(hearthfire.get(key) for key in ("id", "status", "resolution", "implementation_id", "recharge")) == (
        hearthfire_id,
        "active",
        "engine",
        hearthfire_id,
        "per_session",
    )
    engine = {
        hearthfire_id,
        blessing_id,
        "zhael_lucky",
        battle_cry,
        judgment,
        surge,
        shield,
        mark,
        veilstep_id,
        gateway_id,
        walk_id,
        wrath_id,
        thornwall_id,
        verdict_id,
        unravel_id,
        ward_id,
        embrace_id,
        echo_id,
        *passives,
    }
    assert {a["id"] for a in abilities if (a["status"], a["resolution"]) == ("active", "engine")} == engine
    pending = [a for a in abilities if a["id"] not in narrated | engine]
    assert pending == []
    for ability in abilities:
        if ability["id"] in passives:
            assert (ability["recharge"], ability["implementation_id"]) == ("always", ability["id"])
    cry = next(a for a in abilities if a["id"] == battle_cry)
    assert (cry["recharge"], cry["implementation_id"]) == ("long_rest", battle_cry)
    worthy_foe = next(a for a in abilities if a["id"] == judgment)
    assert (worthy_foe["recharge"], worthy_foe["implementation_id"]) == ("per_session", judgment)
    assert all((a["status"], a["resolution"]) == ("pending", "engine") for a in pending)
    for row in rows:
        patron = row["god_id"]
        layer = row["layer_2_resonance"]
        assert layer is not None, patron
        assert [(m["kind"], m["applies_to"], m["value"]) for m in layer["modifiers"]] == EXPECTED_MODIFIERS[patron]
        abilities = row["layer_3_tier_abilities"]
        assert set(abilities) == TIERS
        assert {t: a["name"] for t, a in abilities.items()} == sections[patron]


@pytest.fixture
def read_catalog():
    return lambda rows: admit_gods(rows, archetype_ids(), engine_implementations())[0]


def with_profile(profile, layer="layer_4_synergy_matrix"):
    rows = copy.deepcopy(CATALOG)
    original = next(row for row in rows if row["god_id"] == profile["god_id"])
    if layer in profile:
        original[layer] = copy.deepcopy(profile[layer])
    else:
        del original[layer]
    return rows


def check_field(message: str, patron: str, field: str) -> None:
    pointer = "/" + re.sub(r"\[(\d+)\]", r"/\1", field).replace(".", "/")
    assert f"{patron}: {pointer}:" in message or f"{patron}.{field}:" in message


def valid_cases():
    cases = list(CORPUS["valid"])
    for kind, spec in CORPUS["vocabulary"].items():
        for predicate in spec["predicates"]:
            profile = copy.deepcopy(cases[0]["profile"])
            profile["layer_2_resonance"]["modifiers"] = [dict(kind=kind, applies_to=predicate, value=spec["sample"])]
            cases.append(dict(id=f"{kind}/{predicate}", profile=profile))
    return cases


@pytest.mark.parametrize("case", valid_cases(), ids=lambda case: case["id"])
def test_valid_profiles_reach_loader(case, read_catalog):
    profile = case["profile"]
    rows = copy.deepcopy(CATALOG)
    original = next(row for row in rows if row["god_id"] == profile["god_id"])
    original.update({field: copy.deepcopy(value) for field, value in profile.items() if field.startswith("layer_")})
    assert read_catalog(rows) == rows


@pytest.mark.parametrize("case", CORPUS["invalid"], ids=lambda c: c["id"])
def test_invalid_profiles_reach_loader(case, read_catalog):
    with pytest.raises(ValueError) as error:
        read_catalog(with_profile(case["profile"], case["field"].split(".")[0]))
    check_field(str(error.value), case["patron"], case["field"])


@pytest.mark.parametrize("case", CORPUS["context_clause_cases"], ids=lambda c: c["id"])
def test_context_profiles_reach_loader(case, read_catalog):
    profile = copy.deepcopy(CORPUS["valid"][0]["profile"])
    clause = profile["layer_4_synergy_matrix"]["cleric"]["clauses"][0]
    clause.update(CORPUS["context_clause"] | case.get("set", {}))
    for field in case.get("remove", []):
        del clause[field]
    rows = with_profile(profile)
    if "field" not in case:
        assert read_catalog(rows) == rows
        return
    with pytest.raises(ValueError) as error:
        read_catalog(rows)
    check_field(str(error.value), "veythar", f"layer_4_synergy_matrix.cleric.clauses[0].{case['field']}")


@pytest.mark.parametrize("shape", [None, {}, [], [None]])
def test_invalid_catalog_shape(shape, read_catalog):
    with pytest.raises(ValueError, match=r"gods|god_id"):
        read_catalog(shape)


@pytest.mark.parametrize(
    "defect", ["duplicate_patron", "duplicate_ability", "cross_catalog_ability", "missing_id", "blank_id", "numeric_id"]
)
def test_invalid_catalog_identity(defect, read_catalog):
    rows = copy.deepcopy(CATALOG)
    if defect == "duplicate_patron":
        duplicate = copy.deepcopy(rows[0])
        for tier, ability in duplicate["layer_3_tier_abilities"].items():
            ability["id"] = f"veythar_duplicate_{tier}"
        rows.append(duplicate)
        field = "veythar.god_id"
    elif defect == "duplicate_ability":
        tiers = rows[0]["layer_3_tier_abilities"]
        tiers["devoted"]["id"] = tiers["acknowledged"]["id"]
        field = "veythar.layer_3_tier_abilities.devoted.id"
    elif defect == "cross_catalog_ability":
        rows[0]["layer_3_tier_abilities"]["acknowledged"]["id"] = "veythar_fixture_shared"
        duplicate = copy.deepcopy(rows[0])
        duplicate["god_id"] = "veythar_fixture"
        for tier in ("devoted", "exalted"):
            duplicate["layer_3_tier_abilities"][tier]["id"] = f"veythar_fixture_{tier}"
        rows.append(duplicate)
        field = "veythar_fixture.layer_3_tier_abilities.acknowledged.id: duplicate ability id"
    else:
        rows[0]["god_id"] = {"missing_id": None, "blank_id": " ", "numeric_id": 2}[defect]
        if defect == "missing_id":
            del rows[0]["god_id"]
        field = "/god_id"
    with pytest.raises(ValueError, match=re.escape(field)):
        read_catalog(rows)


@pytest.mark.parametrize("case", CORPUS["layer_1_cases"], ids=lambda c: c["id"])
def test_layer_1_profile_reaches_loader(case, read_catalog):
    profile = copy.deepcopy(CORPUS["valid"][0]["profile"])
    gift = profile["layer_1_gift"]
    gift.update(case.get("set", {}))
    if "delete" in case:
        del gift[case["delete"]]
    rows = with_profile(profile, "layer_1_gift")
    if "field" in case:
        with pytest.raises(ValueError) as error:
            read_catalog(rows)
        check_field(str(error.value), "veythar", "layer_1_gift." + case["field"])
    else:
        assert read_catalog(rows) == rows


def test_god_matrices_follow_supplied_archetypes() -> None:
    rows = copy.deepcopy(CATALOG)
    for row in rows:
        matrix = row["layer_4_synergy_matrix"]
        matrix["champion"] = matrix.pop("warrior")
    roster = archetype_ids()
    registry = engine_implementations()
    assert admit_gods(rows, (roster - {"warrior"}) | {"champion"}, registry)[0] == rows
    with pytest.raises(ValueError, match=r"exact archetype roster.*warrior.*champion"):
        admit_gods(rows, roster, registry)


def test_active_gift_follows_supplied_implementation_registry() -> None:
    rows = copy.deepcopy(CATALOG)
    mortaen = next(row for row in rows if row["god_id"] == "mortaen")
    mortaen["layer_1_gift"]["implementation_id"] = "alternate_gift"
    roster = archetype_ids()
    registry = engine_implementations()
    assert admit_gods(rows, roster, {**registry, "alternate_gift": "alternate:handler"})[0] == rows
    with pytest.raises(ValueError, match=r"mortaen.layer_1_gift.implementation_id"):
        admit_gods(rows, roster, registry)
