import json

from _prompt_render_fixtures import prompt_baseline_path, render_prompts


def test_prompts_match_reviewed_baseline():
    expected = json.loads(prompt_baseline_path().read_text())
    actual = render_prompts()
    assert len(expected) == 38
    assert expected.keys() == actual.keys()
    assert all(isinstance(value, str) and value for value in actual.values())
    assert actual == expected


if __name__ == "__main__":
    # From the repo root, run once per pack with PYTHONPATH=apps/agent and
    # GAME_PACK_DIR set to games/fixture or games/divineruin. Review both JSON diffs.
    from catalog_fixtures import load_runtime_catalog_fixtures

    load_runtime_catalog_fixtures()
    prompt_baseline_path().write_text(json.dumps(render_prompts(), indent=2, ensure_ascii=False, sort_keys=True) + "\n")
