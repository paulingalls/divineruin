import json

import pytest

from spell_voice_rules import is_area_spell


def test_unknown_area_classification_refuses():
    with pytest.raises(ValueError, match="Unknown spell"):
        is_area_spell("unreviewed_spell")


def silence_state():
    from tests.combat.test_combat_spatial import spatial_state

    state = spatial_state()
    assert state.spatial is not None
    state.spatial["zones"] = {"quiet": {"kind": "silence", "center_id": "core", "radius_ft": 10}}
    return state


def test_typed_silence_survives_real_spatial_boundaries():
    from combat_spatial import facts
    from encounter_scene import validate_scene
    from session_data import CombatState

    state = silence_state()
    assert state.spatial is not None
    scene = {
        "enemies": [{"id": "b", "creature_id": "goblin_scout", "role": "standard"}],
        "scene_placement": {
            "party_start": {"x": 0, "y": 0, "z": 0},
            "companion_start": {"x": 0, "y": 0, "z": 0},
            "actors": {"b": state.spatial["positions"]["b"]},
            "locations": state.spatial["locations"],
            "zones": state.spatial["zones"],
        },
    }
    assert validate_scene(scene)["zones"]["quiet"]["kind"] == "silence"
    restored = CombatState.from_dict(json.loads(json.dumps(state.to_dict())))
    assert restored.spatial == state.spatial
    assert facts(restored, "a")["zones"]["quiet"]["kind"] == "silence"


@pytest.mark.parametrize("kind", [None, True, 1, "generic", "Silence", "fire"])
def test_malformed_silence_zone_kind_refuses_at_real_boundaries(kind):
    from combat_spatial import validate_spatial
    from session_data import CombatState

    state = silence_state()
    assert state.spatial is not None
    state.spatial["zones"]["quiet"]["kind"] = kind
    with pytest.raises(ValueError, match="zone"):
        validate_spatial(state.spatial, ["a", "b"])
    with pytest.raises(ValueError, match="zone"):
        CombatState.from_dict(state.to_dict())


def test_silence_uses_position_and_explicit_kind():
    from spell_voice_rules import is_silenced
    from tests.combat.test_combat_spatial import spatial_state

    generic = spatial_state()
    assert not is_silenced(generic, "a")
    assert not is_silenced(None, "a")
    state = silence_state()
    assert state.spatial is not None
    assert not is_silenced(state, "a")
    assert is_silenced(state, "b")
    state.spatial["positions"]["b"]["x"] = 40.00001
    assert not is_silenced(state, "b")
    state.spatial["positions"]["a"]["x"] = 30
    assert is_silenced(state, "a")
    state.spatial["zones"]["second"] = {"kind": "silence", "center_id": "b", "radius_ft": 0}
    assert is_silenced(state, "b")
    with pytest.raises(ValueError, match="Unknown position"):
        is_silenced(state, "missing")
    state.spatial = None
    with pytest.raises(ValueError, match="placement"):
        is_silenced(state, "a")


def test_silence_refusal_is_typed_and_narratable():
    from spell_voice_rules import require_speech

    state = silence_state()
    assert state.spatial is not None
    require_speech(state, "a")
    with pytest.raises(ValueError, match="b is silenced and cannot speak"):
        require_speech(state, "b")
