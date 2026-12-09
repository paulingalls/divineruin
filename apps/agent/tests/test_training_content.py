import json

from pack_files import pack_file

CONTENT_DIR = pack_file("")


def _load_json(filename: str) -> list[dict]:
    path = CONTENT_DIR / filename
    assert path.exists(), f"{filename} not found at {path}"
    with path.open() as f:
        return json.load(f)


class TestTrainingActivityTypesContent:
    def test_midpoint_prompts_have_authored_text(self):
        for entry in _load_json("training_activity_types.json"):
            assert len(entry["midpoint_decision"]["prompt"]) > 10

    def test_matches_python_training_activity_config(self):
        from training_rules import TRAINING_ACTIVITY_CONFIG

        data = _load_json("training_activity_types.json")
        by_id = {entry["id"]: entry for entry in data}

        for activity_type, cfg in TRAINING_ACTIVITY_CONFIG.items():
            dur, decision = cfg.duration, cfg.decision
            assert activity_type in by_id, f"{activity_type} missing from JSON"
            entry = by_id[activity_type]
            assert entry["first_half_min_seconds"] == dur.first_half_min
            assert entry["first_half_max_seconds"] == dur.first_half_max
            assert entry["second_half_min_seconds"] == dur.second_half_min
            assert entry["second_half_max_seconds"] == dur.second_half_max
            assert entry["midpoint_decision"]["prompt"] == decision.prompt
            json_option_ids = [o["id"] for o in entry["midpoint_decision"]["options"]]
            py_option_ids = [o.id for o in decision.options]
            assert json_option_ids == py_option_ids
