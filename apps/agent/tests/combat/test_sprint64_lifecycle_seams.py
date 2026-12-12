import json

import pytest
from _hollow_resonance_fixtures import hollow, scenario
from pack_files import pack_file

import combat_spatial
from combat_spatial_entry import build_spatial
from combat_state import CombatState
from encounter_scene import validate_scene

pytestmark = pytest.mark.shipped_pack_pending


def test_dead_authored_hollow_aura_is_absent_after_persisted_reload():
    _, state, _ = scenario(distance=5)
    encounter = next(
        row
        for row in json.loads((pack_file("encounter_templates.json")).read_text())
        if row["id"] == "ruins_mawling_pair"
    )
    source, other = hollow("mawling_1"), hollow("mawling_2")
    state.participants = [state.participants[0], source, other]
    state.initiative_order = [actor.id for actor in state.participants]
    state.spatial = build_spatial(
        validate_scene(encounter),
        [("player_1", {"speed": 30})],
        [{"id": actor.id, "speed": 30} for actor in (source, other)],
    )
    state.spatial["positions"]["player_1"] = dict(state.spatial["positions"][source.id])
    zone_id = f"{source.id}_corruption_aura"
    assert "player_1" in combat_spatial.facts(state, "player_1")["zones"][zone_id]["members"]
    source.is_dead = True
    source.hp_current = 0
    reloaded = CombatState.from_dict(state.to_dict())
    facts = combat_spatial.facts(reloaded, "player_1")
    assert zone_id not in facts["zones"]
    assert other.id in facts["positions"]
