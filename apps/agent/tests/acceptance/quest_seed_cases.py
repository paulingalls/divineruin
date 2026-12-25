"""Invalid quest rows and the diagnostic each must produce at content admission."""

from pathlib import Path

from acceptance.content_plan_state import read_catalog, write_catalog

QUEST_ERRORS = ("duplicate_quest_stage", "unknown_quest_npc", "wrong_prerequisite_stage")


def author_quest_error(content: Path, kind: str) -> str:
    quests = read_catalog(content, "quests")
    if kind == "duplicate_quest_stage":
        quest = quests[0]
        stage = quest["stages"][0]
        quest["stages"].append(stage)
        expected = f"quests.json: {quest['id']}: stages: duplicate stage id {stage['id']!r}"
    elif kind == "wrong_prerequisite_stage":
        quest = next(row for row in quests if row["id"] == "fixture_beacon_watch")
        quest["prerequisite"] = {"all": [{"quest_stage": {"quest": "fixture_bell", "stage": "fixture_take_watch"}}]}
        expected = (
            "quests.json: fixture_beacon_watch: /prerequisite/all/0/quest_stage/stage: "
            "unknown stage 'fixture_take_watch' in quest 'fixture_bell'"
        )
    elif kind == "unknown_quest_npc":
        quest = next(row for row in quests if row["id"] == "fixture_bell")
        quest["stages"][0]["completion_conditions"] = {
            "type": "npc_interaction",
            "npc": "fixture_gude_typo",
            "topic": "the tide bell",
        }
        expected = "quests.json: fixture_bell: stages[0].completion_conditions.npc: unknown NPC 'fixture_gude_typo'"
    else:
        raise ValueError(f"unknown quest error {kind!r}")
    write_catalog(content, "quests", quests)
    return expected
