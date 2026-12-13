"""Catalog recipient data must survive the runtime parsing boundaries."""

import json

import pytest
from combat.test_spell_damage_lands import spell_fight as spell_fight
from pack_files import pack_file

from spells import parse_spell_row

# Certifies the authored spell recipient-shape inventory.
pytestmark = pytest.mark.pack_acceptance

CONTENT = pack_file("spells.json")


def test_catalog_recipient_profiles_survive_the_real_parser():
    expected = {
        "arcane_magic_missile": "projectiles",
        "arcane_elemental_burst": "radius",
        "arcane_fireball": "radius",
        "arcane_lightning_bolt": "line",
        "arcane_chain_lightning": "chain",
        "arcane_meteor_swarm": "radius",
        "divine_sacred_word": "caster_radius",
        "divine_flame_strike": "cylinder",
        "primal_ice_storm": "radius",
    }
    actual = {}
    for row in json.loads(CONTENT.read_text()):
        spell = parse_spell_row(row["id"], row)
        profile = spell.combat_damage or {}
        if "recipients" in profile:
            actual[spell.id] = profile["recipients"]["shape"]
    assert actual == expected
