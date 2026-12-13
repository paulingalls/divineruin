import json
from pathlib import Path

from _prompt_render_fixtures import render_prompts

BASELINE = Path(__file__).parent / "fixtures/prompt_split_baseline.json"


def test_prompts_match_reviewed_baseline():
    expected = json.loads(BASELINE.read_text())
    actual = render_prompts()
    assert len(expected) == 38
    assert expected.keys() == actual.keys()
    assert all(isinstance(value, str) and value for value in actual.values())
    assert actual == expected


if __name__ == "__main__":
    # Run with PYTHONPATH=apps/agent from the repo root; review the resulting diff.
    from catalog_fixtures import load_runtime_catalog_fixtures

    load_runtime_catalog_fixtures()
    BASELINE.write_text(json.dumps(render_prompts(), indent=2, ensure_ascii=False, sort_keys=True) + "\n")
