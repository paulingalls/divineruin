# proof-family: catalog-seeding
import asyncio
import importlib
import json
import re
import uuid
from pathlib import Path

import pytest
from acceptance._seed_snapshot import production_mode, rows
from acceptance.test_creature_catalog import seed_content
from pack_files import scratch_pack


def test_quest_rows_commit_and_schema_refusals_roll_back(
    fresh_migrated_db: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    pack = scratch_pack(tmp_path, monkeypatch)
    monkeypatch.setenv("DATABASE_URL", fresh_migrated_db)
    production_mode(monkeypatch)
    monkeypatch.setenv("CONTENT_CACHE_PREFIX", f"quest-hints-{uuid.uuid4().hex}:")

    quest_file = pack / "quests.json"
    authored = json.loads(quest_file.read_text())
    assert authored
    asyncio.run(seed_content.main())
    before = asyncio.run(rows(fresh_migrated_db))["quests"]
    committed = {row["id"]: row["data"].get("global_hints", {}) for row in before}
    assert committed == {quest["id"]: quest["global_hints"] for quest in authored}
    assert all(
        len(re.findall(r"[.!?]+(?=\s|$)", line)) <= 2
        for hints in committed.values()
        for lines in hints.values()
        for line in lines
    )

    quest = next(row for row in authored if row["id"] == "fixture_bell")
    hints = quest.pop("global_hints")
    stage = "fixture_clear_bell"
    other_stage = "fixture_absent_stage"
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
        assert f"quests.json: fixture_bell: {diagnostic}" in capfd.readouterr().out

    quest["global_hints"] = hints
    first_stage = quest["stages"][0]
    conditions = first_stage["completion_conditions"]
    content_check = importlib.import_module("content_check")
    kind = conditions["type"]
    conditions["type"] = "location_reched"
    quest_file.write_text(json.dumps(authored))
    unknown_kind = "quests.json: fixture_bell: /stages/0/completion_conditions/type: 'location_reched' is not one of"
    assert content_check.main() == 1
    assert unknown_kind in capfd.readouterr().out
    with pytest.raises(SystemExit) as refusal:
        asyncio.run(seed_content.main())
    assert refusal.value.code == 1
    assert unknown_kind in capfd.readouterr().out
    assert asyncio.run(rows(fresh_migrated_db))["quests"] == before

    conditions["type"] = kind
    location = conditions.pop("location")
    quest_file.write_text(json.dumps(authored))
    missing_location = (
        "quests.json: fixture_bell: /stages/0/completion_conditions/location: required property is missing"
    )
    assert content_check.main() == 1
    assert missing_location in capfd.readouterr().out
    with pytest.raises(SystemExit) as refusal:
        asyncio.run(seed_content.main())
    assert refusal.value.code == 1
    assert missing_location in capfd.readouterr().out
    assert asyncio.run(rows(fresh_migrated_db))["quests"] == before

    conditions["location"] = location
    first_stage["on_complete"]["xp"] = "10"
    quest_file.write_text(json.dumps(authored))
    with pytest.raises(SystemExit) as refusal:
        asyncio.run(seed_content.main())
    assert refusal.value.code == 1
    assert (
        "quests.json: fixture_bell: /stages/0/on_complete/xp: '10' is not of type 'integer'" in capfd.readouterr().out
    )
    assert asyncio.run(rows(fresh_migrated_db))["quests"] == before
