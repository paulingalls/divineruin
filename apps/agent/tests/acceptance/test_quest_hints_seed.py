import asyncio
import importlib
import json
import re
import uuid
from pathlib import Path

import pytest
from acceptance.test_seed_atomic import ROOT, rows, seed_content


def test_quest_hints_commit_and_invalid_maps_roll_back(
    fresh_migrated_db: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("DATABASE_URL", fresh_migrated_db)
    monkeypatch.setenv("SEED_PRODUCTION", "1")
    monkeypatch.setenv("CONTENT_CACHE_PREFIX", f"quest-hints-{uuid.uuid4().hex}:")
    monkeypatch.setattr(seed_content, "CONTENT_DIR", tmp_path)
    for name in seed_content.TABLE_MAP:
        (tmp_path / name).write_bytes((ROOT / "content" / name).read_bytes())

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

    validators = importlib.import_module("seed_catalogs")

    async def accept_typescript(_snapshot: dict) -> None:
        return None

    quest = next(row for row in authored if row["id"] == "emris_research")
    hints = quest.pop("global_hints")
    stage = "stage_2_mentor_letter"
    other_stage = "stage_1_assess_defenses"
    lines = hints[stage]
    field = "quests[emris_research].global_hints"
    entry = f"{field}.{stage}"
    variants = [
        (None, field, "is not an object"),
        ([], field, "is not an object"),
        ({**hints, other_stage: lines}, field, f"references unknown stage '{other_stage}'"),
        ({key: value for key, value in hints.items() if key != stage}, field, f"is missing stage '{stage}'"),
        ({**hints, stage: lines[0]}, entry, r"is not an? (list|array)"),
        ({**hints, stage: lines[:2]}, entry, "must contain exactly three hints"),
        ({**hints, stage: [*lines, lines[0]]}, entry, "must contain exactly three hints"),
        ({**hints, stage: [*lines[:2], 1]}, f"{entry}[2]", "is not a string"),
        ({**hints, stage: ["  ", *lines[1:]]}, f"{entry}[0]", "must not be blank"),
    ]
    for bypass, skip in [("_validate_typescript", accept_typescript), ("_validate_python", lambda _: None)]:
        with monkeypatch.context() as gate:
            gate.setattr(validators, bypass, skip)
            for invalid, path, reason in variants:
                quest.pop("global_hints", None)
                if invalid is not None:
                    quest["global_hints"] = invalid
                quest_file.write_text(json.dumps(authored))
                capfd.readouterr()
                refusal = None
                try:
                    asyncio.run(seed_content.main())
                except ValueError as error:
                    refusal = error
                assert asyncio.run(rows(fresh_migrated_db))["quests"] == before, (bypass, invalid)
                assert refusal is not None
                diagnostics = f"{refusal}\n{capfd.readouterr().err}"
                assert re.search(rf"{re.escape(path)} {reason}", diagnostics), diagnostics
                assert ("TypeScript runtime catalog validation failed" in str(refusal)) == (
                    bypass == "_validate_python"
                )
