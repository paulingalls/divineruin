"""Authored patron enhancements through the content and registered command boundaries."""

import json
import re
from pathlib import Path

import pytest
from pack_files import pack_file
from patron_ability_walk import AbilityWalk

from _gods_content import load_gods

# The complete shipped god-by-archetype matrix and its documented clauses.
pytestmark = pytest.mark.pack_acceptance

ROOT = Path(__file__).resolve().parents[3]
ROSTER = {row["id"] for row in json.loads((pack_file("archetypes.json")).read_text())}


def doc_rows():
    doc = (ROOT / "docs/game_mechanics/game_mechanics_patrons.md").read_text()
    patron_sections = doc[doc.index("\n### Veythar,") : doc.index("\n### The Unbound Path")]
    sections = re.split(r"^### ", patron_sections, flags=re.M)[1:]
    expected = {}
    for section in sections:
        patron = section.split(",", 1)[0].lower()
        table = section.split("**Layer 4 — Archetype Resonance**", 1)[1]
        rows = re.findall(r"^\| ([^|]+) \| (Natural|Divine|Unexpected|Primary) \| ([^|]+) \|$", table, re.M)
        for archetypes, kind, effect in rows:
            for archetype in archetypes.lower().split(", "):
                if (patron, archetype, kind) == ("veythar", "seeker", "Unexpected"):
                    continue
                if kind == "Primary":
                    assert (patron, archetype) == ("kismet", "oracle")
                    kind = "Natural"
                expected[patron, archetype] = (kind.lower(), effect)
    return expected


def test_doc_authored_effects_are_verbatim():
    catalog = {g["god_id"]: g for g in load_gods()}
    for (patron, archetype), (kind, effect) in doc_rows().items():
        row = catalog[patron]["layer_4_synergy_matrix"][archetype]
        assert row["type"] == kind, (patron, archetype)
        assert " ".join(c["effect"] for c in row["clauses"]) == effect, (patron, archetype)


def test_natural_rows_have_mechanics_and_stay_close_to_domain_roster():
    authored = doc_rows()
    for god in load_gods():
        patron = god["god_id"]
        natural = {a: r for a, r in god["layer_4_synergy_matrix"].items() if r["type"] == "natural"}
        baseline = sum(p == patron and kind == "natural" for (p, _), (kind, _) in authored.items())
        assert len(natural) <= baseline + 2, patron
        for archetype, row in natural.items():
            assert any(c["resolution"] == "engine" for c in row["clauses"]), (patron, archetype)


async def test_all_authored_pairs_and_guest_selection(dev_db_pool):
    from patron_synergy import get_archetype_synergy

    catalog = load_gods()
    authored = {g["god_id"]: g["layer_4_synergy_matrix"] for g in catalog}
    for matrix in authored.values():
        assert matrix is not None
        assert set(matrix) == ROSTER
    async with AbilityWalk(dev_db_pool) as w, AbilityWalk(dev_db_pool) as guest:
        await w.patch(**{"class": "warrior", "divine_favor": {"patron": "kaelen", "level": 40, "max": 100}})
        w.sd.party.members.append(guest.sd.party.primary)
        for patron, matrix in authored.items():
            for archetype, expected in matrix.items():
                await guest.patch(**{"class": archetype, "divine_favor": {"patron": patron, "level": 40, "max": 100}})
                assert get_archetype_synergy(archetype, patron) == expected
                assert all(clause["status"] == "active" for clause in expected["clauses"]), (patron, archetype)
                result = await w.command("query_info", {"kind": "patron"}, actor=guest.player)
                assert result["synergy"] == expected, (patron, archetype)
        assert get_archetype_synergy("warrior", "none") is None
        for archetype, patron, error in (
            ("unknown", "kaelen", "archetype"),
            ("unknown", "none", "archetype"),
            ("warrior", "unknown", "patron"),
        ):
            with pytest.raises(ValueError, match=error):
                get_archetype_synergy(archetype, patron)
        for archetype in (None, "unknown"):
            await w.patch(**{"class": archetype, "divine_favor": {"patron": "kaelen", "level": 40, "max": 100}})
            assert "archetype" in await w.command("query_info", {"kind": "patron"}, error=True)
        await w.patch(divine_favor={"patron": "unknown", "level": 40, "max": 100})
        assert "unknown patron" in await w.command("query_info", {"kind": "patron"}, error=True)
        for favor in ({"patron": "none"}, {"patron": None}, {}):
            await w.patch(divine_favor={**favor, "level": 0, "max": 100})
            result = await w.command("query_info", {"kind": "patron"})
            assert result["synergy"] is None and result["state"] == "Unbound"
            assert result["resonance"] == {"current": 0, "state": "stable"}
            assert result["autonomy"]["tier"] == "Self-Reliant"
            assert {c["id"] for c in result["capabilities"]} == {
                "unbound_veil_clarity",
                "unbound_raw_channeling",
                "unbound_veil_mastery",
            }


def test_kismet_foretold_words_clauses():
    kismet = next(god for god in load_gods() if god["god_id"] == "kismet")
    for archetype in ("bard", "diplomat"):
        row = kismet["layer_4_synergy_matrix"][archetype]
        assert row["name"] == "Foretold Words"
        assert row["clauses"] == [
            {
                "effect": "Social encounters: once per NPC per session, know the exact DC of the next social check before attempting",
                "status": "active",
                "resolution": "engine",
                "implementation_id": "kismet_foretold_words",
            }
        ]
