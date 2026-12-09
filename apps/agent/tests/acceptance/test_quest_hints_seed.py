import asyncio
import json
import re
import shutil
import uuid
from pathlib import Path

import pytest
from acceptance.test_seed_atomic import rows, seed_content
from pack_files import pack_file


def test_quest_hints_commit_and_invalid_maps_roll_back(
    fresh_migrated_db: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    tmp_path = tmp_path / "content"
    tmp_path.mkdir()
    monkeypatch.setenv("DATABASE_URL", fresh_migrated_db)
    monkeypatch.setenv("SEED_PRODUCTION", "1")
    monkeypatch.setenv("CONTENT_CACHE_PREFIX", f"quest-hints-{uuid.uuid4().hex}:")
    shutil.copytree(pack_file(""), tmp_path, dirs_exist_ok=True)
    monkeypatch.setenv("GAME_PACK_DIR", str(tmp_path.parent))

    quest_file = tmp_path / "quests.json"
    authored = json.loads(quest_file.read_text())
    assert {quest["id"]: len(quest["stages"]) for quest in authored} == {
        "greyvale_anomaly": 8,
        "investigate_aldric": 3,
        "defend_millhaven": 2,
        "emris_research": 2,
    }
    asyncio.run(seed_content.main())
    before = asyncio.run(rows(fresh_migrated_db))["quests"]
    committed = {row["id"]: row["data"].get("global_hints", {}) for row in before}
    assert sum(map(len, committed.values())) == 15
    assert committed == {quest["id"]: quest["global_hints"] for quest in authored}
    assert all(
        len(re.findall(r"[.!?]+(?=\s|$)", line)) <= 2
        for hints in committed.values()
        for lines in hints.values()
        for line in lines
    )

    quest = next(row for row in authored if row["id"] == "emris_research")
    hints = quest.pop("global_hints")
    stage = "stage_2_mentor_letter"
    other_stage = "stage_1_assess_defenses"
    lines = hints[stage]
    variants = [
        (None, "/global_hints: required property is missing"),
        ([], "/global_hints: [] is not of type 'object'"),
        ({**hints, other_stage: lines}, f"global_hints: references unknown stage '{other_stage}'"),
        ({key: value for key, value in hints.items() if key != stage}, f"global_hints: is missing stage '{stage}'"),
        ({**hints, stage: lines[0]}, f"/global_hints/{stage}"),
        ({**hints, stage: lines[:2]}, f"/global_hints/{stage}"),
        ({**hints, stage: [*lines, lines[0]]}, f"/global_hints/{stage}"),
        ({**hints, stage: [*lines[:2], 1]}, f"/global_hints/{stage}/2"),
        ({**hints, stage: ["  ", *lines[1:]]}, f"/global_hints/{stage}/0"),
    ]
    for invalid, diagnostic in variants:
        quest.pop("global_hints", None)
        if invalid is not None:
            quest["global_hints"] = invalid
        quest_file.write_text(json.dumps(authored))
        with pytest.raises(SystemExit) as refusal:
            asyncio.run(seed_content.main())
        assert refusal.value.code == 1
        assert asyncio.run(rows(fresh_migrated_db))["quests"] == before
        assert f"quests.json: emris_research: {diagnostic}" in capfd.readouterr().out
