"""Both languages parse the same authored catalog; this lane executes the Python parser."""

import json
from collections import Counter, defaultdict
from pathlib import Path

from pack_files import pack_file

from mentor_variants import parse_mentor_variant_row
from npcs import get_npc_sync

_ROOT = Path(__file__).resolve().parents[3]
_CONTENT = pack_file("")

_VARIANT_COUNT = 88
_MARTIAL_ARCHETYPES = {"warrior", "guardian", "skirmisher", "rogue", "spy", "bard"}


def _load(name: str) -> list[dict]:
    return json.loads((_CONTENT / name).read_text())


def _variants() -> list[dict]:
    return _load("mentor_variants.json")


def test_exact_entry_count_and_every_row_parses():
    rows = _variants()
    assert len(rows) == _VARIANT_COUNT
    for row in rows:
        parse_mentor_variant_row(row["id"], row)  # raises on any malformed row


def test_ids_are_unique():
    # Seed upserts by id, so a duplicate id silently seeds fewer distinct DB rows
    # while the count and 2-per-technique checks still pass. Pin uniqueness here.
    ids = [row["id"] for row in _variants()]
    dupes = {i: n for i, n in Counter(ids).items() if n > 1}
    assert not dupes, f"duplicate variant ids would seed <{_VARIANT_COUNT} distinct rows: {dupes}"


def test_every_ability_id_is_a_real_martial_elective():
    abilities = _load("archetype_abilities.json")
    martial_electives = {
        a["id"] for a in abilities if a["archetype_id"] in _MARTIAL_ARCHETYPES and a["ability_type"] == "elective"
    }
    for row in _variants():
        variant = parse_mentor_variant_row(row["id"], row)
        assert variant.ability_id in martial_electives, f"{variant.id} -> unknown elective {variant.ability_id}"


def test_every_mentor_id_is_an_existing_npc():
    npc_ids = {n["id"] for n in _load("npcs.json")}
    for row in _variants():
        variant = parse_mentor_variant_row(row["id"], row)
        assert variant.mentor_id in npc_ids, f"{variant.id} -> unknown mentor {variant.mentor_id}"


def test_every_martial_elective_has_exactly_two_variants():
    counts = Counter(parse_mentor_variant_row(r["id"], r).ability_id for r in _variants())
    assert len(counts) == 44
    offenders = {ability: n for ability, n in counts.items() if n != 2}
    assert not offenders, f"expected 2 variants per technique, got {offenders}"


def test_variant_effect_contains_base_ability_effect():
    """Variants and bases must not become independent sources of the same authored contract."""
    abilities = {a["id"]: a for a in _load("archetype_abilities.json")}
    for row in _variants():
        variant = parse_mentor_variant_row(row["id"], row)
        base = abilities[variant.ability_id]
        assert base["effect"] in variant.effect, (
            f"{variant.id}: base effect not contained in variant effect — stale copy after a base edit?"
        )


# Each culture prices a variant by a fixed delta on its base technique's cost — the
# mechanical half of the cultural identity the effect suffix states in words: Drathian spends
# more body, Keldaran trades body for control, Thornwarden buys precision, Tidecaller
# discounts. A base with no stamina left to spend (bard's two 0-stamina electives) takes the
# stamina half of the delta on focus instead, so the culture still prices in its own direction.
_CULTURE_COST_DELTA = {
    "Drathian Clans technique": (1, 0),
    "Keldaran Holds technique": (-1, 1),
    "Thornwardens technique": (0, 1),
    "Tidecallers technique": (-1, 0),
}


def _expected_cost(base: dict, culture: str) -> tuple[int, int]:
    d_stamina, d_focus = _CULTURE_COST_DELTA[culture]  # KeyError = an unpriced new culture
    stamina, focus = base["stamina"], base["focus"]
    if stamina + d_stamina < 0:
        # No body left to trade: the stamina discount moves onto focus, and the focus SURCHARGE
        # it was buying goes with it — a trade with nothing to fund is not a trade. Keeping both
        # halves would cancel to zero and price the variant IDENTICALLY to its base, which is a
        # variant that is not one; the guard would then demand exactly that. It did, and
        # bard_silver_tongue_keldaran shipped at the base cost with this file green.
        d_focus = min(d_focus, 0) + d_stamina
        d_stamina = 0
    return stamina + d_stamina, focus + d_focus


def test_variant_cost_follows_its_culture_delta():
    """Cultural modifiers change resource costs as well as effect values."""
    abilities = {a["id"]: a for a in _load("archetype_abilities.json")}
    offenders = {}
    for row in _variants():
        variant = parse_mentor_variant_row(row["id"], row)
        base = abilities[variant.ability_id]["cost"]
        expected = _expected_cost(base, variant.cultural_attribution)
        actual = (variant.cost.stamina, variant.cost.focus)
        if actual != expected:
            offenders[variant.id] = f"(stamina, focus) {actual}, expected {expected}"
    assert not offenders, f"variant costs must follow their culture's delta: {offenders}"


def test_no_variant_costs_exactly_its_base():
    """A zero clamp can hide an incorrectly equal base and variant cost."""
    abilities = {a["id"]: a for a in _load("archetype_abilities.json")}
    offenders = {}
    for row in _variants():
        variant = parse_mentor_variant_row(row["id"], row)
        base = abilities[variant.ability_id]["cost"]
        if (variant.cost.stamina, variant.cost.focus) == (base["stamina"], base["focus"]):
            offenders[variant.id] = (base["stamina"], base["focus"])
    assert not offenders, f"variants costing exactly their base offer the player no choice: {offenders}"


def test_each_culture_is_taught_by_exactly_one_mentor():
    """Mentor voice must remain coherent across the learning interaction."""
    culture_mentors: dict[str, set[str]] = defaultdict(set)
    for row in _variants():
        variant = parse_mentor_variant_row(row["id"], row)
        culture_mentors[variant.cultural_attribution].add(variant.mentor_id)
    offenders = {c: sorted(ms) for c, ms in culture_mentors.items() if len(ms) != 1}
    assert not offenders, f"each culture must map to exactly one mentor, got {offenders}"


def test_every_mentor_id_resolves_in_npc_catalog():
    """An unknown mentor must not silently become the guild master."""
    for row in _variants():
        variant = parse_mentor_variant_row(row["id"], row)
        assert get_npc_sync(variant.mentor_id) is not None, (
            f"{variant.id} -> mentor {variant.mentor_id} missing from the NPC catalog"
        )


def test_narration_cues_vary_within_each_culture():
    """A shared generic cue makes otherwise distinct techniques sound identical."""
    culture_cues: dict[str, list[str]] = defaultdict(list)
    for row in _variants():
        variant = parse_mentor_variant_row(row["id"], row)
        culture_cues[variant.cultural_attribution].append(variant.narration_cue)
    offenders = {c: len(cues) for c, cues in culture_cues.items() if len(set(cues)) == 1}
    assert not offenders, f"these cultures have all-identical narration_cues (robotic): {offenders}"


def test_all_narration_cues_are_unique():
    """Same-named techniques still need distinct cues."""
    cues = [parse_mentor_variant_row(r["id"], r).narration_cue for r in _variants()]
    dupes = {c: n for c, n in Counter(cues).items() if n > 1}
    assert not dupes, f"narration_cues must be unique across the catalog; collisions: {dupes}"
